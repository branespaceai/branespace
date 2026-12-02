# ADR-162: Durable Browser-Profile Shell Binding And Stable Installed Origin Boundary

Date: 2026-09-05

## Status

Accepted

Owner-approved in-place amendment, 2026-11-12, coordinated with ADR-175:
preliminary presenter resolution, status, unchanged waits and host-only rechecks
may retain only a successful active-binding observation for the exact binding,
installation and origin, for at most two seconds from read start, on demand without
a timer. Missing, inactive and failed observations deny and are never cached.
Registration/revocation fences reuse and publication through commit settlement;
older or overlapping reads cannot republish an old active answer. Cross-process
revocation may therefore take up to two seconds to appear in these preliminary
checks. Proof consumption, presenter/tool-operation session issuance, turn/input
acceptance claims, effect-journal admission and delivery of a new approval review
always observe current storage once in that operation, joining its existing writer
where available. A prior snapshot is insufficient. No cached answer grants proof,
session or effect authority. Existing local bearer-only content routes are unchanged;
managed disclosure retains its independent fresh authorization.

Amended by ADR-175 on 2026-10-05 for temporary native pre-Core setup authority, unavailable through ordinary open, pairing or renewal.
Installation/origin and listeners may span both modes; setup authority retires before fresh normal authority. The v2 proof is unchanged, without an external binding registry or restored-history shortcut.
Amended by ADR-175 on 2026-10-24: an already-authorized setup tab may explicitly renew through separate memory-only proof within the original four-hour native session. This is setup-only delegation; ordinary browser bindings, open and renewal still grant no setup authority.

Accepted on 2026-09-05 after the owner approved stable origins, browser-profile credentials, explicit pairing, bearer-free renewal, scoped revocation and transient composition locks.

Normative companion: docs/adr/companions/2026-09-05-local-shell-browser-binding-v2-contract.md

Owner-directed in-place amendment, 2026-09-21: replace the initial concurrent-presenter admission cap with expiry- and issuance-rate-bounded retention so ordinary browser use cannot exhaust page access.

Owner-approved in-place amendment, 2026-10-14: personal OS-user login startup wraps the installed supervisor, superseding the packaging deferral without changing browser authority.

Packaging clarification, 2026-10-14: prepared public TLS roots are explicit at entry and clean-exec launch.
Owner-approved normal update amendment, 2026-10-16: one installation-owner operation coordinates settled replacement, registration and restart, superseding the 2026-10-14 manual re-registration/resume requirement for compatible updates. Amended by ADR-175 on 2026-10-16 for bounded compatible-storage admission within that operation.
Amended by ADR-175 on 2026-10-18: normal updates may capture a required personal selected-database backup; explicit same-instance restoration remains a separate native-owner action. Its personal-recovery clarification below preserves fresh native pairing and excludes historical browser authority.
Owner-approved download amendment, 2026-10-14: separate macOS application acquisition authenticates an exact release before executing it; local replacement grants no acquisition authority.
Owner-approved Linux acquisition amendment, 2026-10-19: native APT/DNF repository verification extends application-download trust to explicit Linux package versions, with owner-controlled OpenPGP keys and separately pinned staging/production feeds. The macOS boundary and normal-update custody remain unchanged.
Owner-approved DNF4 amendment, 2026-11-30: a separately packaged transaction helper retains the normal installer operation through removal by DNF4.
Owner-approved ownership amendment, 2026-10-15: distributed application inputs may be root-owned and publicly readable on macOS/Linux instead of requiring current-user ownership and private metadata; private instance/service custody is unchanged.
Owner-approved Windows distribution amendment, 2026-10-20: Authenticode with an owner-pinned signer authenticates exact application payloads; administrator-owned read-only application inputs extend shared installation to Windows without changing private instance custody or normal-update authority.
Owner-approved update discovery amendment, 2026-10-21: explicit native checks use an installation-owner-configured HTTPS advisory index; selected Update retains exact native acquisition and normal-update authority. Scheduled checks and unattended installation remain separate.
Linux acquisition and update clarification, 2026-11-30. Native packages built for different distribution releases can share a name, version and CPU while requiring different package-manager ABIs. The protected installed application binds the native distribution and release whenever the application uses a distribution-specific feed.
Owner-approved Homebrew amendment, 2026-10-26: released stock package-manager removal/install phases may carry one bounded native handoff. Settled service removal may precede full replacement verification; authenticated execution, selected-storage admission and restart retain their existing gates. Explicit recovery is required when safe restoration cannot be proved.
Owner-approved Windows amendment, 2026-10-15: local-only, explicitly user-protected named pipes replace the Windows native-control deferral; verified peer identity and bounded I/O preserve the existing installed-runtime authority.

Amends: ADR-040, ADR-042, ADR-126

Builds on ADR-074, ADR-122, ADR-123, ADR-134, ADR-147, and ADR-153.
Coordinated clarification, 2026-10-15: acquisition, installed launch and personal startup consume ADR-126's authenticated, versioned runtime-support bounds; legacy records keep exact-host admission. Unsupported hosts fail actionably without data mutation, fallback or new browser authority.
Amended by ADR-164 on 2026-09-05 for Core-generation identity and on 2026-09-06 for non-secret supervisor-lifetime identity; currentness rules appear below.
Amended by ADR-164 on 2026-09-25: fixed-origin development Core replacement preserves Origin and browser custody; Vite stays externally owned.
Amended by ADR-164 on 2026-10-04: confirmed operator restart after child settlement starts a new supervisor lifetime, retaining listeners and binding/hold custody.

Amended by ADR-172 on 2026-10-04 for plugin-owned calendar calculation, canonical scheduled occurrence admission and explicit finite deferred local presentation authority.
Only that scheduling boundary changes; ordinary execution, browser authority and per-effect permissions remain exact.

## Context

ADR-040/ADR-042 authority expires with Core. Browser profiles need independent access to the same home and recovery after sleep/restart without view loss; loopback reachability alone must not grant it.
Stable origins and asymmetric bindings meet that need, changing installation identity, credential custody, HTTP authority and process topology.

## Decision

### Installed Runtime And Stable Shell Origin

One Branespace home owns one non-secret `installation_id` and one Shell origin:

```text
http://127.0.0.1:<persisted OS-assigned port>
```
The supervisor acquires one per-home runtime lock. On first launch it binds an actual listener to `127.0.0.1:0` and retains it,
reads the assigned port, and atomically persists installation metadata before passing the bound listener to the Shell child.
Later launches bind exactly the persisted port. A conflict fails closed; it never silently selects another origin.

The supervisor separately binds and retains the private Core listener and keeps both listeners across bounded child restart.
A duplicate ordinary invocation attaches to the existing per-home runtime and opens its stable origin.

The operations are deliberately distinct:

```text
shell.open  -> open the stable non-secret origin; mint no authority
shell.pair  -> create one explicit short-lived trusted browser launch
```

Explicit OS-user-authorized origin-rebind recovery may select another OS-assigned port, preserve Core-owned data, revoke every old-origin binding, and require fresh pairing.
Stable-listener custody is an installed-runtime concern; OS-user login startup follows the personal desktop profile below.

### Personal desktop startup and normal updates (2026-10-16 amendment)

Personal OS-user login startup wraps the supervisor with an exact release and prepared installation identity. The OS manager owns bounded outer recovery, never resets child budgets, and stops known failures for explicit recovery.
Private registration/status is operational, not domain truth. Automatic startup never opens a browser, issues pairing, initializes storage, changes databases or resumes unaccepted effects; setup and initial pairing precede login registration.
Open starts or attaches at the stable non-secret origin. Managed boot-before-login authority remains with ADR-174; this personal profile adds no kernel service or companion.

Under the 2026-12-02 clarification, the desktop remembers the exact Personal workspace for installation updates when its OS user completes native setup or successfully opens an existing workspace. Start at login is a separate choice. Turning it off retains update participation and removes the login job. If an earlier installation replacement already requires storage recovery, the user reviews it through the existing native storage action first. Enrollment alone grants no storage maintenance or service startup. The explicit update below admits compatible storage for stopped participants and leaves them stopped. If an active foreground workspace cannot confirm settlement, its user must stop it before retrying. Shared installations continue to use protected participant records and ordinary user-side custody, without searching for homes.

An earlier direct installation may have paired the OS user's default Personal SQLite workspace before desktop Open recorded its participation. A same-user native review may remember that exact stopped workspace after the prior verified application confirms its current store and active pairing at its saved origin. Inspection alone grants no enrollment. Confirming enrollment creates only the private update registration. The normal separately authorized update still binds the previous and candidate applications and retains all storage and service checks.

An explicit normal Update or native package-manager operation binds the inspected old and replacement selections, installation owner, affected registrations and prior running state. Verify exact candidate availability, compatibility and integrity before disrupting service. Checking for updates grants no installation authority; the manual discovery boundary below governs channel selection and explicit acquisition. Scheduled checks and unattended installation remain separate decisions.
The owning installer alone replaces its files: in-app package updates delegate to a fixed native manager operation with normal privilege handling. Shared installations account for every registered consumer, including other users and dormant startup entries, through minimal protected operational records containing no credentials, conversation data or executable commands.
Each same-user coordinator fences new intake and waits for actual owner settlement under ADR-164. The hold serializes with submissions, Run starts, channels, schedules, maintenance and computer/effect ownership; forceful shutdown is not readiness. Busy, unreachable or unknown active consumers postpone before mutation. Cancelling preparation restores intake only before replacement or maintenance begins.
A native entrypoint takes shared application custody before loading replaceable code and retains it through descendants. The installer requires exclusive custody before unpacking, with a protected pending record surviving hook gaps and reboot. Only verified completion or explicit repair clears that hold; a one-time idle check or warning-only hook is insufficient.
Private runtime and storage authority stays with its OS user. Package hooks neither execute user-supplied commands nor load candidate Python as root to inspect homes. Cross-user signalling and registration/removal require native proof; dormant consumers reconcile the exact verified update on their next launch.
The exact update delegates compatible selected-storage admission under ADR-175, including required personal database/file backup capture with a demonstrated recovery route. ADR-175’s 2026-10-22 amendment permits separately authorized forward recovery from an earlier backup while keeping the selected version; it changes no installer authority. It never delegates restoration or managed-service enrollment. Once package, release and storage checks succeed, re-register and restart only previously running instances at their existing origins, preserving home, database, installation identity and browser bindings. No second approval or manual Resume is required for compatible success.
Uncertain completion retains an attention hold and inspectable recovery state. Ordinary Open/Start cannot clear this update hold. Neither acknowledgement loss nor a retained old executable proves rollback or permits replay: retained binaries are not database rollback, and an uncertain exchange is never blindly repeated or reversed. Updates grant no pairing, plugin permissions or effect replay.
Owner-authorized uninstall settles consumers and retires exact startup definitions and registrations before removing application files; uncertain retirement cannot report complete removal. Private instance data remains until a separate explicit deletion action.

Standalone re-registration remains a distinct explicit native operation with selected-storage review and no file-replacement authority. Re-registration grants no download trust, migration, pairing, effect replay or rollback. Standalone local replacement remains limited to one registered personal instance at a fixed user app path, verified staging, settled shutdown, retained old bundle and exact intent reconciliation; it continues to refuse shared/package application paths. These helpers cannot substitute for the normal update operation above.
The prepared runtime carries distribution-pinned public CA roots, explicitly selected at application entry and clean-exec launch rather than ambient/host-Python trust. Missing prepared trust fails closed; explicit connection-specific CA configuration retains precedence.
Roots follow distribution updates, not host-dependent Keychain changes. TLS server authentication grants no network effects, plugin admission or browser authority; managed trust remains governed by ADR-173/174/175.

#### Stock Homebrew removal/install handoff (2026-10-26 amendment)

For an explicit Homebrew operation whose supported lifecycle removes the old package before staging its replacement, a settled pause and removal may precede full candidate compatibility and storage inspection. This bounded exception changes the ordering above, not acquisition trust: new native helpers are authenticated before execution, and exact candidate and storage checks precede database mutation or resumed service. Busy or unreachable owners still postpone before removal. There is no dependency on modifying Homebrew.

Before retirement, each ordinary-account owner retains exact private selections, installation identities and prior-running state. A protected native checkpoint binds only minimal public coordinates to the initiating manager operation. Its temporary handoff is a reference, never authority by itself; copied, stale, consumed or changed references cannot authorize startup. A completed removal with the exact live handoff is distinct from a first install, an unrelated later reinstall and an incomplete removal. Compatible completion restores the same registrations and starts only previously running instances. Explicit uninstall leaves no active background service and grants no future automatic reactivation.

The first admitted replacement binds the operation before maintenance. Package-manager rollback callbacks cannot select an older generation, repeat an uncertain effect or infer database rollback from restored files. Known-safe failure may restore and restart the verified old selection only with proof that storage has not advanced and all affected owners can be reconciled. Otherwise preserve the hold and provide an explicit native Finish update or Repair installation action, including when the application is partly removed. Ordinary start, login and reboot do not clear this hold.

The existing same-user storage/backup implementation remains the only maintenance path; elevated package hooks never read private databases or execute user-supplied commands. ADR-164 settlement, ADR-175 storage authority, managed services and browser binding semantics are unchanged. This is an in-place amendment to installed-runtime lifecycle ownership, not a new update service or normative companion. Requiring an upstream lifecycle extension and extracting a separate live runtime were rejected in favor of adapting the existing native installer to a released manager's supported hooks.

### Native DNF4 transaction ownership (2026-11-30 amendment)

On supported DNF4 systems, the production `branespace` RPM requires the exact version, release and architecture of `branespace-dnf4-transaction`. Both packages require the existing Branespace production signing key and authenticated repository metadata. The helper acts only for the selected Branespace package transaction and its own retention or removal. It supplies the manager-selected action, authenticated digest and package identity to the existing native coordinator. Ordinary accounts retain settlement, backup, storage, restart and recovery authority.

DNF4 removes an erased plugin before dispatching final transaction results. The helper therefore survives `dnf remove branespace` and retains the operation and its holds through application removal. Completion requires the bound successful native transaction, exact package actions, current RPM database generation and protected installed or absent file evidence under native writer custody. A changed, failed, interrupted or unverifiable operation preserves outstanding holds for explicit repair without replay. A later optional `dnf remove branespace-dnf4-transaction` requires fresh proof that the application, registrations and all outstanding holds or recovery work are absent. The helper supplies no background service, application authority or private storage access.

### Shared application inputs (2026-10-15 amendment)

Native packages share read-only application inputs. Application readers admit current-user or root ownership on macOS/Linux and public read access to metadata/catalogues, rejecting group/world writable inputs, foreign owners, indirect paths and special files. Runtime contained-link rules remain unchanged.
Reading the catalogue grants no plugin installation, activation or permissions. Instance data, selections, locks and service records retain private current-user custody through separate readers.
Exact interpreter, release, compatibility and selected-storage checks still apply; root ownership is not download authentication or release qualification. Host administrators remain within the existing trust boundary. The read boundary grants no startup, pairing, maintenance or effect authority; normal updates retain the separate custody above.

### Application acquisition (2026-10-14 and 2026-10-19 amendments)

The official HTTPS website and bootstrap script are initial trust inputs for explicit immutable-release acquisition. Same-source checksums do not protect against initial-bootstrap compromise. Application signing remains owner-controlled and distinct from the website and ADR-176's plugin publisher, Registry and release signer. The compatibility record and lock remain release authority; native signatures add no automatic updates or rollback protection.

Personal macOS delivery admits immutable-release acquisition before local replacement. Before any candidate code executes, verify exact bytes/coordinates, Apple's Developer ID chain, the owner-pinned team and application identity, code/resource integrity and notarization through Gatekeeper acceptance. Ad-hoc signatures, another developer or missing verification fail closed without disabling platform checks. These signatures add no channel freshness. Signing uses narrowly justified interpreter entitlements, without blanket launcher exceptions or plugin sandboxing claims.

Linux acquisition delegates to APT or DNF using a dedicated owner-controlled OpenPGP application-release identity. Signing keys remain outside Cloudflare, plugin Registry signing and build/test outputs. Staging and production use distinct keys, feeds and pinned fingerprints; disposable R&D keys cannot authorize production. The bootstrap pins the selected channel's public-key fingerprint and repository, and installs only an explicit requested version for a supported architecture. A feed cannot nominate a replacement root; key changes require explicit operator-controlled configuration.

APT requires repository-scoped Signed-By authentication of signed release metadata, index hashes and package bytes, with signed expiry and native expiry checks. DNF requires both signed repository metadata and RPM package signatures. A required refresh failure stops acquisition; stale cache, unavailable-feed fallback or disabled verification cannot turn failure into success. Native DNF refresh settings do not establish cryptographic freshness, and neither profile promises rollback prevention.

Publication verifies package identity, architecture, exact bytes and the full release selection before signing. Immutable packages and digest-named indexes precede the signed catalog that references them; partial publication cannot expose missing or different package bytes. Separate application-release storage serves immutable coordinates that publication cannot replace with different bytes; its website serves public bytes without signing keys.

Repository eligibility is scoped to Branespace package names. The native manager owns shared application files and ordinary OS dependency resolution; acquisition grants no instance creation, database choice, startup registration, browser pairing, storage maintenance, plugin publication or effect replay. Acquisition does not grant installation ownership; an independent installer cannot overwrite package-managed files. Installed compatibility verification and normal-update custody still apply. Same-user native compromise remains excluded.

HTTPS plus adjacent hashes lacks independent feed authentication; a separate application TUF service would duplicate native verification for APT/DNF. Deferral leaves requested Linux installation unavailable. Native signatures are the bounded choice, with signer and initial-bootstrap compromise outside their protection. This amendment does not authorize production publication or declare release qualification. The browser companion is unchanged; no acquisition companion, kernel abstraction or new ADR identity is added.

### Windows application distribution (2026-10-20 amendment)

The official HTTPS bootstrap and explicitly selected Chocolatey source are initial trust inputs for an explicit immutable release with a required SHA-256 digest. Before executing a native installer or candidate entrypoint, require successful Windows Authenticode verification and an owner-configured allowed signing identity; a publisher display name is insufficient. An authenticated manifest binds the complete payload bytes, architecture and existing compatibility selection. A signed executable beside an unauthenticated archive is insufficient. Branespace-authored entrypoints carry the Branespace signature; third-party runtime files retain their notices and are covered by the authenticated manifest.
Signing authority remains separate from Cloudflare, plugin Registry signing and ordinary build/test jobs. Staging and production use separate signer policies and coordinates; disposable test keys cannot authorize production. A new signer requires an explicit owner-controlled trust update, never a downloaded feed decision. Failed or unavailable native verification stops acquisition without weakening Windows protections. This does not promise SmartScreen reputation, channel freshness, rollback prevention or plugin safety.

Windows application readers additionally admit a dedicated package tree owned by Administrators or SYSTEM, whose effective protected access permits modification only by those trusted host principals. Ordinary users may read and execute application files. Reject writable-by-ordinary-user ancestors or contents, substituted identities, unexpected reparse paths, named streams and unsupported file objects; explicitly admitted runtime containment remains unchanged. The existing private personal application profile remains separate. Instance data, credentials, selections, locks, service records and recovery state retain private current-user custody through their existing readers.
PowerShell and Chocolatey use the same native installation owner, with application files outside Chocolatey's replaceable recipe directory. Authentication and the existing normal-update coordinator precede replacement. Package scripts neither open private databases nor execute user-supplied commands as administrator. Verified native cross-user signalling preserves each user's instance authority; forceful termination is not idle readiness. Dormant registrations reconcile the exact verified update under the existing normal-update policy. Install creates no instance or browser authority; updates preserve database choice, identity and origin, while uninstall retains private instance data.

Windows publisher verification and shared-file custody require a usable signing identity and native conformance evidence. HTTPS-only checksums would place all authentication in the bootstrap and hosting path; exclusively personal files would avoid shared custody but not meet ordinary administrator-managed Chocolatey installation. No new privileged service, datastore, ADR number or normative companion is introduced. ADR-175 storage authority and this ADR's browser-binding companion are unchanged. Acceptance authorizes implementation, not release qualification, certificate purchases or public publication.

### Manual application update discovery (2026-10-21 amendment)

An explicit native Check for updates reads a bounded advisory index from the HTTPS origin and release track configured by the installation owner. Protected application inputs bind that distribution, platform/architecture and installation owner before network access. Staging and production remain separate; preview enrollment and changing a private distribution are explicit owner actions. A downloaded index cannot nominate commands, local paths, trust roots, another origin or a different installation owner. Source/development launches without a configured distribution make no update request.

The index advertises only published release coordinates and compatibility bounds derived from existing release records. Publication verifies referenced bytes and native recipe/feed availability before advertising them. A check sends no instance, account, database, conversation or plugin inventory. No braneID is required. Opening the application alone does not check. Checking neither downloads candidate code nor stops Core, changes storage or requests elevation. Failed, malformed or unavailable metadata is a failed check, never evidence of being up to date; observations do not become durable release authority.

For distribution-specific Linux packages the native installation owner selects the feed using the operating system's distribution ID and release. That pair binds the protected installed configuration, advisory URL and index, signed native repository and exact package bytes. A change of distribution requires a new owner selection. Existing installations using a portable feed retain their original index and can discover only portable offers. The website cannot move an installation between package managers, distributions or releases. Native authentication and replacement checks still apply.

Selecting Update authorizes acquisition through the existing platform verifier and owning native installer or package manager. Authenticate the actual candidate and match its version, package revision and compatibility selection to the accepted proposal before service disruption; direct acquisition additionally binds exact bytes. Changed manager selection requires a fresh proposal. This retains normal-update settlement, required backup and compatible storage admission, protected replacement, prior-running restart and uncertain-result repair. Ordinary browser requests gain no installation authority.

The advisory index is authenticated by the configured HTTPS endpoint, not an independent release signer. It cannot replace native signature verification, release compatibility or installation ownership. Compromised hosting can omit releases or advertise stale signed releases; this boundary promises neither cryptographic freshness nor rollback prevention. Older or equal selections are not ordinary update offers. Explicit repair/reinstallation remain separate, and in-memory observations cannot authorize later replacement.

Package-manager-only discovery leaves direct downloads without a common check; a separately signed update service adds another release authority. The bounded advisory flow reuses the existing website and native trust with those stated limitations. It introduces no kernel primitive, datastore, signer, ADR identity or companion. Acceptance authorizes implementation, not scheduled checking, unattended installation, qualification or public publication. ADR-175 storage semantics and the browser-binding companion are unchanged.

### One Durable Credential Per Browser Profile

Each paired browser profile owns an independent canonical opaque `binding_id` and a non-extractable ECDSA P-256 private `CryptoKey` in the Shell origin's IndexedDB.
Core durably stores only the matching canonical 91-byte SPKI public key and event-backed binding lifecycle. Several bindings may share the same installation, origin, and `local.node.operator`; none of those tuples is unique.

The private key is neither exported nor routinely rotated. A binding remains active until explicit revocation, browser key loss, installation identity replacement, deliberate origin rebind, or explicit future credential migration.
A transactionally enforced active-binding quota is tunable; sixteen is the initial default, not an architecture constant.

This binding is installation-scoped browser authority, not a Connection, secret-vault entry, account, human identity, plugin principal, permission grant, or durable bearer.
Every paired browser accesses the same Core-owned home; tab state, layout, drafts, scroll, iframes, and ADR-134/ADR-153 composition remain disposable.

### Cryptographic Contract

The v2 proof uses ECDSA P-256, ECDSA/SHA-256, exact 64-byte IEEE-P1363 signatures and unpadded base64url.
Core validates both P-256 scalars, converts P1363 to DER, imports only canonical 91-byte P-256 SPKI,
and verifies with `cryptography`. There is no durable-credential HMAC fallback, algorithm negotiation,
silent downgrade or routine binding-key rotation. Feasibility evidence cannot change this contract or qualify later releases.

### Core-Generated One-Use Signing Inputs

Core retains exact bytes for short-lived process-local challenges as `signing_input_base64url`.
The browser signs them without reconstructing JSON or authoring bound facts: protocol, operation,
challenge/binding identities, installation, exact origin, Core-derived scope, expiry, 32-byte nonce and request facts.
Challenges live approximately thirty seconds. Atomic consumption precedes verification, including malformed/invalid proofs.
Replay returns versioned `challenge_consumed`; restart makes outstanding challenges `challenge_unknown`.

### Initial Registration Uses Dual Proof

Only an explicit trusted launch may register a binding. The browser submits a pending
non-extractable P-256 key's public SPKI while holding the current ADR-040 bearer and launch presenter.
Registration proves identical Core-generated bytes with both ECDSA under the proposed key
and HMAC-SHA-256 under the one-time launch-presenter key.

One launch commits at most one binding. Registration request and launch grant are durable
idempotency identities: exact duplicates return that binding; conflicting reuse fails.
Pre-commit uncertainty retains pending key, binding and registration identities. After challenge
consumption or expiry, explicit pairing may bind a fresh launch to that unchanged intent, never a replacement key.
After commit, renewal recognizes the binding even if the registration response was lost.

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
local control channel: permission-restricted Unix-domain IPC on macOS/Linux and
local-only named pipes on Windows.

Windows control requires a protected explicit current-user DACL, remote-client rejection and first-server-instance exclusion.
Both endpoints verify their connected peer's current-user identity before authority-bearing data; clients confer no impersonation authority. Names bind the private home but are never credentials, and caller-supplied PIDs prove nothing.
Closed operations and 16 KiB frames retain bounded connection/I/O, cancellation and handle cleanup. Foreign, busy or unverifiable endpoints fail closed without HTTP fallback, broader ACLs or elevation; uncertain mutations are never automatically retried.
Private file/lock custody and exact child-handle/listener transfer preserve the supervisor's ownership and ADR-164's settlement, generation and recovery rules. Same-user native compromise and host administrators remain outside the isolation guarantee.
This replaces platform deferral to admit the personal installed workflow without a second credential protocol. It grants no new pairing, service, storage or effect authority; the browser proof and closed control protocol are unchanged.

Revocation targets one `binding_id` and serializes against challenge,
presenter, and pairing issuance through one binding-authority coordinator.
Durable revocation purges that binding's challenges, pairing launches,
registration grants, renewal results, and presenters. Every presenter-gated
operation must require a healthy coordinator, an active binding, a live
presenter, and matching immutable binding provenance. Cleanup failure after the
durable revocation disables the coordinator fail closed until restart.

Revocation cannot retroactively terminate requests admitted solely by the shared, non-identifying ADR-040 bearer.
Immediate per-binding termination of ordinary bearer commands remains a later contract;
binding-derived authority and trust management fail immediately. The 2026-11-12
amendment permits only preliminary host-only observations to lag cross-process
revocation by at most two seconds; local revocation fences reuse through settlement.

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

Under exclusive maintenance and coordinator fencing, rebuild validates the event stream,
clears derived rows, replays registration/revocation and verifies the projection in one transaction.
Publication follows commit; no unconditional trigger may prevent that controlled delete.

The installation bootstrap file holds only installation id, loopback host/port, schema version and an optional non-authorizing initial-pairing marker.
Binding truth lives in the selected Core database; ADR-175 coordinates database, file and configuration recovery, preserving installation identity.
Prior-history registrations remain historical facts with recorded lifecycle unchanged. Under recognized personal recovery, ordinary access, renewal, pairing approval, management and active-binding quotas use only registrations canonically created in the admitted current history.
Replaying an old registration identity cannot create a new binding. The native owner uses the existing trusted launch and dual-proof pairing flow for a fresh binding.
Restoration itself creates no pairing, bearer, presenter or permission grant; Origin and proof formats are unchanged. Portable import needs new identity and pairing.

### HTTP And Compatibility Boundary

The companion fixes additive v2 endpoints, binary signing frames, schemas, bounds, errors, idempotency, quotas, event payloads and projection.
Mutating or allocating requests require exact expected Origin and proxy-validated external Host, strict method/media type, bounded body and closed fields before challenge allocation or mutation.
All authority responses and errors are `no-store`. CORS is not authentication.

ADR-042 v1 launch and generation-bound HMAC reattachment remain byte-exact, including timestamp equality.
The stable-origin cutover requires a fresh v2 trusted launch because a new origin cannot read a prior random-port IndexedDB record.
No cross-origin storage migration or silent v1 reinterpretation is claimed; failed registration, renewal or coordinator validation never permits v2 to fall back to v1.

In-place amendment, 2026-09-13: normal Vite entry uses durable v2 binding instead of expiring v1 reattachment.
Explicit `serve --shell-url` may establish existing home metadata at that exact fixed `127.0.0.1` origin;
an existing different origin is a conflict, never an implicit rebind. Vite validates its listener's exact
external Host, strips caller proxy claims, and supplies the protected Host header. Initial dual proof,
renewal, revocation, and non-extractable key custody are unchanged. An expired v1 credential or an
onboarding-completed state cannot authorize migration: first v2 pairing remains explicit. Byte-exact v1
endpoints remain compatibility contracts. Development has no retained listeners or supervised availability
claim and is not installed-runtime continuity qualification. This closes the observed eight-hour lockout
without extending ephemeral credential lifetime.

The Shell origin uses pinned first-party assets, strict CSP, safe rendering, no third-party scripts and ADR-153 opaque sandboxing.
Non-extractability prevents private-key export, not `sign()` by compromised same-origin code. Plain HTTP loopback does not authenticate Core against a malicious same-user native process impersonating the exact absent origin.
Same-user native, root and kernel compromise remain outside the local-personal threat boundary.

## Alternatives Considered

- Persisting bearer/presenter authority or rotating HMAC material undermines binding-specific provenance/revocation and still needs a stable origin.
- One binding per origin/installation loses independent browser-profile keys, provenance, quotas and revocation.
- Minting authority on ordinary open conflates duplicate invocation with an explicit trust decision.
- Rebuilding composition on authority changes mistakes ephemeral credential identity for durable view ownership.
- Local-transfer-only bundles do not meet public acquisition needs; a separate application TUF root adds freshness and rotation beyond the initial explicit-version profile. Manual prepare/update/resume fails ordinary package-manager expectations; retained immutable generations avoid in-place replacement but still require retention and schema coordination.

## Consequences

Installed homes retain stable origins, recover authority without an old bearer, preserve views through transient loss and pair/revoke profiles independently while meaningful data remains Core-owned.
This requires per-home supervision, public-key projections/events, strict challenges/coordinators, IndexedDB/WebCrypto custody and origin-conflict recovery.
Portable selective export, hostile-native-process defense and immediate revocation of already bearer-admitted commands remain later work. Windows admission requires native implementation evidence; it is not release qualification.
