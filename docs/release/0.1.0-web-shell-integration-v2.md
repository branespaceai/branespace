# Branespace 0.1.0 Web Shell Integration Contract v2

## Contract status

This document is the non-authoritative production integration contract for the
current first public Web Shell product. It records the exact release scope and
acceptance expectations that a compatibility record may select; it does not
make an architecture decision, amend an ADR, or claim that the Shell has been
qualified.

The governing decisions are
[ADR-042 · Source only](../adr/ADR-042-local-shell-authority-token-handoff.md),
[ADR-126 · Source only](../adr/ADR-126-separately-pinned-web-shell-artifact-and-loopback-proxy-boundary.md),
[ADR-134 · Source only](../adr/ADR-134-durable-agent-session-and-conversation-turn-boundary.md),
[ADR-136 · Source only](../adr/ADR-136-contextual-artifact-agent-run-and-model-inference-boundary.md),
[ADR-137 · Source only](../adr/ADR-137-core-owned-live-agent-activity-stream-boundary.md),
[ADR-138 · Source only](../adr/ADR-138-plugin-owned-durable-session-context-composition-boundary.md),
[ADR-140 · Source only](../adr/ADR-140-plugin-owned-cross-session-semantic-neighborhood-and-spatial-projection-boundary.md),
and
[ADR-141 · Source only](../adr/ADR-141-plugin-authorable-construction-contract-and-local-envelope-boundary.md).
The [security policy](../../.github/SECURITY.md) defines the supported trusted-
host boundary. If this document conflicts with an Accepted ADR, the ADR wins.

The previous
[v1 integration contract · Source only](0.1.0rc1-web-shell-integration-v1.md) remains an
unchanged record of the separate sequential trusted-host approval-presenter
profile. Selecting v2 does not silently select that profile, and selecting v1
does not qualify the product surface described here.

`MUST`, `MUST NOT`, `SHOULD`, and `MAY` below describe conformance to this
release contract only. A Shell is compatible only when one exact compatibility
record selects this document and the exact qualified artifacts and envelopes
named below.

## Closed product envelope

The v2 qualification exercises these trusted, bundled surfaces.

- one host-owned onboarding flow and System surface;
- one or more Agentic views, each bound to exactly one Core-owned durable
  Agentic session;
- durable completed-turn history, current-turn contextual attachments, and
  transient live activity under their exact accepted contracts; and
- the optional Spatial presentation over the exact validated semantic
  neighborhood, with the ordinary linear conversation as the primary
  accessible surface.

The bundled frontend modules execute in the trusted Shell and are part of the exact Shell artifact. The trusted frontend module loader reads the verified package.

Separate contracts cover the following operations outside this Shell acceptance gate.

- initiating generic Construction History / Linear Operators Stack work from
  HTTP, the trusted Shell, the Web Shell, or a backend plugin;
- calling `construction.transform` through generic capability invocation;
- remote plugin package acquisition, installation from registry metadata, or
  marketplace updates;
- arbitrary or third-party frontend modules, dynamically loaded app surfaces,
  or a plugin UI authority bridge;
- a public CDN, remote Shell host, remote Core, browser-to-Core traffic, or
  CORS topology; and
- automatic Core, Shell, plugin, or dependency update and fallback.

ADR-141 defines the trusted local CLI projection for Construction. System can browse Registry metadata. Package acquisition and verification follow the separate authenticated Registry contracts. [ADR-176 · Source only](../adr/decisions/extensions/ADR-176-authenticated-registry-publication-and-local-package-acquisition.md)

## Artifact and compatibility identity

The Web Shell is a separately versioned, separately digest-pinned artifact. It
is never copied into the Core wheel or source distribution. Its release
manifest and compatibility record MUST jointly bind:

- the exact Shell source revision and clean source-tree identity;
- the exact dependency-lock digest and dependency inventory;
- the build command and the exact Node, npm, TypeScript, Vite, and platform
  build coordinates mechanically bound by the qualified build receipt and
  compatibility record;
- the built asset-tree digest, including every public asset;
- the Shell server source digest and its production runtime coordinate;
- this integration contract's path, version, and digest;
- the supported operating-system, architecture, and browser envelope; and
- the exact compatible Core and bundled first-party plugin artifact
  coordinates.

A version label, branch, source directory, development build, or independently
matching component is not a substitute for the complete digest-bound tuple.
Launch MUST fail closed before opening a trusted browser URL when any selected
coordinate, digest, or supported envelope does not match.

Node, npm, TypeScript, and Vite are build-time tools only. The ordinary-user
distribution MUST contain or select its exact separately pinned production
runtime and launcher; it MUST NOT require the user to install Node, run
`npm install`, invoke Vite, or expose a mutable source tree. The artifact MUST
contain no external runtime asset dependency or CDN reference.

The release process MUST build from the exact lock in an isolated clean tree,
produce an inventory and notices for shipped dependencies, and prove that two
clean builds under the same declared build envelope have the same asset-tree
digest. Rollback ordinarily selects a previously qualified complete
Shell/Core/plugin tuple; it never mixes a prior asset tree with a current
server or lock.

The owner-approved 2026-08-25 build-only legal policy permits an authenticated
npm package to omit a retained full license text only when its exact lock entry
and authenticated tarball agree on an allow-listed SPDX license, lifecycle
scripts are disabled, its mechanically derived scope is build-only, and the
bounded scan finds no evidence of its material in any distributed byte. The
SBOM MUST disclose that no full text was retained. A production dependency or
any package with detected redistributed material still requires its applicable
full license and attribution texts and fails closed when they are absent or
ambiguous.

`0.1.0` is the bootstrap exception because no earlier public Web Shell tuple
exists. Its closed rollback-selection record therefore has status
`unavailable_first_public_release`, selects no prior tuple, and permits no
binary rollback. Recovery remains the stopped-node snapshot procedure using
this same exact qualified tuple. The record binds this compatibility record,
Shell archive, Core compatibility lock, integration contract, and recovery
runbook by SHA-256. A later release MUST select a prior qualified complete
tuple and MUST NOT reuse the bootstrap status.
The first-public bootstrap rule applies once, at the first published release.

## Supported browser envelope

The first-public target is fixed below. These coordinates specify the target;
they do not claim that qualification has passed.

| Coordinate | Required release value |
| --- | --- |
| Operating system and architecture | macOS 27.0.1 (build 26A434), arm64 |
| Browser product and channel | Safari stable |
| Supported browser version rule | Exact 27.0.1 (22625.1.29.11.28); no range |
| Production Shell artifact format | Canonical normalized manifest-bound `.tar.gz` |

The chosen browser MUST support ES modules, Fetch and streaming response bodies,
AbortController, Server-Sent Events parsing, WebCrypto non-extractable HMAC
keys, and IndexedDB storage of a non-extractable `CryptoKey`. WebGL or WebGPU is
optional because the exact accessible linear fallback is mandatory. The
acceptance receipt records the exact browser binary and version actually used;
an emulated DOM is not browser evidence.

Qualification creates fresh stable-Safari W3C WebDriver automation sessions
for the fixed browser-using rows. Their automation windows are isolated test
profiles; this contract does not invent a separate macOS-account or VM
requirement. Every retained browser-row record binds the digest-only identity
of each session it used and directly proves empty origin storage and Cache
Storage before and after that row. The result derives a canonical digest of the
sorted unique session-identity digests, the exact session count, all-session
freshness and storage/cache verdicts, and separate ordinary- and reduced-motion
session counts. At least one genuine session of each motion mode is mandatory;
the count is otherwise not implementation-fixed. Reusing a prior automation
session outside its owned row or row group, normal user browser state, or a
caller-asserted profile label fails the gate.

The Spatial row owns one fresh ordinary-motion installed-product Safari
session. It also independently revalidates the exact current signed
accessibility review and binds the reduced-motion fixed-probe session,
transcript, and check digests into its own content-free observations. The
Accessibility row remains the sole emitter of the two signed-session records,
so the reduced session is not duplicated in the Spatial row or aggregate.
This compositional allocation neither mutates the host motion preference nor
accepts a caller assertion: both rows fail if the signed review, release
coordinates, reviewer trust anchor, or reduced-motion probe evidence differs.

## Runtime topology and lifecycle

The only supported topology is:

```text
browser
  -> trusted Web Shell loopback Origin
  -> relative same-origin /api
  -> Shell-owned reverse proxy
  -> one explicit Branespace Core loopback address
```

Before trusted launch, the local coordinator MUST:

1. verify the Shell artifact and complete compatibility tuple;
2. choose explicit, non-conflicting loopback listeners;
3. start or locate the exact Shell and Core artifacts;
4. configure Core with the exact serialized Shell Origin and configure the
   Shell proxy with the exact Core loopback origin;
5. wait for bounded readiness without disclosing credentials; and
6. give the browser only Core's complete credential-bearing trusted launch
   URL.

Opening the plain Shell URL cannot create command authority. A component may
supervise both processes, but each listener, health result, diagnostic stream,
artifact identity, and shutdown result remains distinct. If Core is
unavailable, the Shell MAY render bounded recovery UI; it MUST NOT substitute
fake data, queue commands in browser storage, or create a second backend.

Graceful shutdown MUST stop accepting new launch work, close both loopback
listeners, drain or terminate proxy connections within a declared bound, and
reap every process it started. Browser closure or Shell shutdown never cancels,
retries, or terminalizes Core-owned Agentic work. Core shutdown and uncertain
provider effects retain the governing durable-session semantics. Forced or
failed shutdown MUST leave bounded diagnostics without a bearer, handoff,
proof, prompt, attachment, response body, or secret.

## Trusted launch, authority, and reattachment

The initial trusted URL carries distinct one-use command and presenter
handoffs in its fragment. Before rendering product UI, starting analytics,
scheduling asynchronous work, or making a network request, bootstrap code
MUST synchronously:

1. capture exactly one canonical value for each required handoff;
2. erase the complete fragment with history replacement; and
3. retain the captured values only in short-lived local variables.

The Shell redeems command authority first and presenter material second through
relative same-origin `/api` requests. Every bootstrap response MUST be
`Cache-Control: no-store`; alternate shapes, schemes, Origins, duplicate
values, expiry, reuse, malformed values, and partial bootstrap fail closed.
The command bearer and presenter key remain closure-owned and memory-only. The
presenter HMAC key is imported non-extractable. A `401` from any trusted
operation invalidates the whole in-memory session and closes command-capable
views; it never triggers silent re-redemption or command replay.

The only reload-surviving material is:

- the opaque reattachment selector;
- its bounded issue and expiry timestamps; and
- one Origin-scoped non-extractable HMAC `CryptoKey` in the trusted Shell's
  IndexedDB record.

The command bearer, presenter key, presenter proof, handoffs, raw reattachment
key bytes, prompts, and response content MUST NOT enter IndexedDB, local or
session storage, cookies, URLs, files, logs, telemetry, or caches. On reload
without a launch fragment, the Shell may attempt one fresh nonce-bound,
Origin-bound proof. Core atomically consumes and rotates its record; the browser
imports the returned replacement key as non-extractable before replacing its
old record. Failure, replay, expiry, wrong Origin, Core-generation loss, or
uncertain rotation clears stale local custody where safely possible and
requires a fresh host launch. It never searches for another session, invokes
work, or approves an effect.

Bundled presentation modules receive typed operations only. They receive no
raw authenticated transport, bearer, handoff, presenter key, reattachment key,
signer, proof, or generic command function. Any decision that Core defines as
an operator approval requires a genuine activation in host-owned chrome; mere
plugin messages, programmatic clicks, profile selection, installation, or an
active bearer are not approval.

## Shell server, proxy, cache, and privacy requirements

The production Shell server MUST:

- bind only to its configured loopback address and explicit port and reject an
  unexpected `Host` value;
- accept exactly one explicit loopback HTTP Core origin, with no credentials,
  path, query, or fragment in that origin;
- serve only regular files beneath the verified artifact root, rejecting
  traversal, alternate separators, encoded escape, symlink escape, missing
  files, unbounded reads, and unsupported methods;
- use an explicit MIME map and `nosniff`; permit `GET` and `HEAD` only for
  assets; and apply SPA fallback only to eligible navigation requests;
- set host HTML, bootstrap data, errors, and every sensitive projection to
  `no-store`; immutable caching is allowed only for content-hashed assets; and
- apply a restrictive self-only content policy, `frame-ancestors 'none'`, no
  remote executable content, no base or form target, no referrer, and
  same-Origin opener isolation.

The `/api` proxy preserves the exact method, path, query, body bytes, response
status, streaming order, and admitted security-relevant headers. It forwards
only an explicit header allowlist, removes hop-by-hop and proxy identity
headers, never synthesizes CORS, and never accepts an alternate upstream from a
browser request. Request and ordinary response bodies are bounded; SSE is
streamed with backpressure and bounded event parsing. Disconnect and timeout
close both sides without retrying a command or provider effect.

The Shell server and browser code MUST NOT log, persist, cache, report, or place
in an error message any authorization value, handoff, presenter or
reattachment material, secret, prompt, attachment bytes, private history,
provider body, or live-activity body. No service worker, analytics, crash
reporter, telemetry endpoint, remote font, or remote asset is admitted in this
release. Provider and registry traffic originates only from Core after the
corresponding explicit local operation; the browser never contacts those
destinations directly.

## Onboarding and System

Onboarding and System are host-owned product surfaces over typed Core
operations. Rendering them never grants authority or changes lifecycle.

Onboarding MUST:

- distinguish `needs_setup`, `configured`, and an explicit restart-required
  result without inferring readiness from browser state;
- show the closed supported provider set and keep contract-only providers
  unavailable for selection;
- let the operator explicitly choose registry metadata probing or a local-
  sources-only path; mounting the view performs no registry network request;
- prepare and apply only the selected exact local source/runtime generation;
- keep inference and embedding provider/model defaults independent; and
- send secret values only to the exact Core connection-onboarding operation,
  never retain or redisplay them, and never store them as plugin settings.

System MUST expose bounded, separately legible views of node health, plugin
source/install/enable/activate/runtime phases, settings, registries, and saved
profiles. Lifecycle commands carry their exact observed source and lifecycle
preconditions. Settings replacement is whole-document compare-and-swap against
the exact activated settings schema. Registry add/update/delete operations are
explicit, identity-checked, and revision-checked. A stale or ambiguous mutation
preserves the user's draft and reconciles from Core; it is not automatically
retried.

Model-only Agentic, sequential Agentic, and embedding-target saved profiles are
separate configuration families. A saved profile or default is selection
intent only: it is not a permission grant, connection credential, active
provider proof, runtime binding, model-egress decision, vector-space authority,
or Run submission. Displaying sequential-profile configuration does not expose
the sequential Run initiation or approval-presenter path. Registry catalog
cards MUST visibly state that acquisition is unavailable and offer no install
action from a remote release.

## Durable Agentic product contract

### Session and turn ownership

One Agentic view projects exactly one Core-owned durable session, whose public
identity is the conversation brane id. Creating a new Agentic view first
creates its Core session. After trusted reattachment, the Shell reconstructs
non-archived sessions from Core and may select one exact session through the
bounded `session` URL query. Browser tabs, selected view, drafts, scroll,
provisional output, and layout remain disposable.

The Shell MUST render the exact turn states `queued`, `running`,
`cancellation_requested`, `cancelled`, `completed`, `failed`, and
`outcome_unknown`. It never derives a successful state from live activity,
provider text, timing, or browser continuity. Rename and archive are explicit
idempotent Core commands; archive is not physical deletion and a tab close is
not archive. At most one non-terminal turn is accepted per session in this
release.

Every create, submit, cancel, rename, archive, and restore intent uses a fresh
private idempotency key scoped to that logical command. A client retries only
the identical request after a proved transport ambiguity and never creates a
new key to redispatch uncertain work. If Core may have accepted a command but
the projection is missing or invalid, the Shell disables repetition and
reconciles through bounded reads.

### History and authority

Ordinary turns use the exact ADR-138 history profile selected by Core: the
model-only history profile without current attachments and the contextual
history profile with them. The Shell never assembles, summarizes, truncates,
reorders, or silently removes prior context. Failed, cancelled, running,
uncertain, and prior attachment content never enters history.

Before submission, the Shell displays the exact saved profile, agent provider,
model provider, model, and data-egress class. History-bearing execution requires
both the exact leaf-model grant and the distinct exact completed-conversation-
text disclosure grant. The Shell displays those requirements separately. An
explicit grant action may atomically activate the required pair but MUST NOT
submit a turn. Revoking history disclosure leaves the independently reusable
leaf grant unchanged. Missing, stale, or revoked authority fails closed with no
context-free fallback.

### Current-turn attachments

Artifact import stores exact local bytes and identities in Core; import alone
does not disclose anything. The composer may select at most the ADR-136 bounds
and MUST display each exact name, media type, size, selected model destination,
and explicit per-turn attachment-egress confirmation before enabling submit.
The Shell sends selectors, never file bytes, with the turn command.

Unsupported media/model combinations, changed artifact identity, absent
confirmation, failed materialization, or provider incompatibility block or fail
the turn. The Shell MUST NOT omit an attachment, convert it to a filename,
switch to a text-only profile, reuse confirmation on another turn, or imply
remote deletion. Removing a composer selection does not delete the durable
local artifact. Historical attachments remain excluded.

### Lifecycle and live activity

The Shell obtains a complete bounded session snapshot before or alongside a
session SSE subscription. It validates every snapshot and activity item,
maintains separate durable and turn-local activity cursors, and falls back to
bounded polling when streaming is unavailable. Reconnect rereads Core; it never
posts another turn.

Only an actual `output_text_delta` received during the current provider attempt
may appear as provisional output. Status, reasoning summaries, and tool
activity remain sanitized transient projections. The Shell MUST NOT label a
completed response replay as streaming, expose raw chain-of-thought or tool
payloads, or persist activity. Buffer loss, reload, and process restart may
remove transient items without changing execution. A durable completed message
replaces or reconciles provisional text and is the only canonical response.

Stop issues the exact idempotent cancellation command. `cancellation_requested`
does not claim that a dispatched provider call, cost, or external effect
stopped. On restart, unclaimed queued work may continue, but a possibly
dispatched turn becomes `outcome_unknown` and is never automatically retried.
Provider diagnosis is limited to Core's closed optional failure code; the Shell
does not infer diagnostics from text or provider identity.

## Spatial and exact accessible linear fallback

Spatial consumes only the exact validated ADR-140 semantic-neighborhood
projection from the pinned local lexical provider. The Shell does not rank
transcripts, inspect Memory-private state, fabricate neighbors, persist scores
or coordinates, or add any neighbor to model context. Camera, pose, depth,
selection, interpolation, and renderer state are disposable.

The ordinary DOM conversation is the default readable and operable surface and
the canonical accessible fallback. Its native **Related** controls expose every
validated eligible target in exact provider identity and rank order in default
linear mode, explicit full Spatial mode, reduced-motion linear mode, and the
linear fallback after acceleration loss. Decorative reader cards or rendered
particles may be capped or absent and therefore are not the completeness
source. Full Spatial mode requires explicit user activation. While active, its
native DOM Spatial cards, complete **Related** list, and Exit control remain
keyboard operable; one bounded activation restores the ordinary reader and
composer. Reduced-motion preference or unavailable acceleration keeps the
ordinary linear surface active.
No semantic target may exist only as a canvas or GPU hit target. Each list item
is a native keyboard-operable control with an accessible name, bounded text
summary, visible focus, and exact navigation outcome. Activation opens the
owning durable session, performs a bounded canonical message read, focuses the
exact message, and reports failure without claiming success.

Freshness has exactly four Shell states:

- `current`: the validated projection may render and navigate;
- `refreshing`: the prior projection may remain visible as updating, but all
  semantic navigation is disabled;
- `degraded`: a replacement failed and the prior projection may remain visibly
  stale, with navigation disabled; and
- `unavailable`: no semantic projection is presented.

Any durable candidate-corpus or exact provider-generation change invalidates
`current` before refresh begins. Only a newly validated exact-provider result
restores it. An empty result renders no semantic particles or placeholder
neighbors.

WebGPU/WebGL initialization, labeled semantic projection, or device loss may
disable accelerated mode but MUST NOT remove the DOM conversation or Related
list. Reduced-motion preference disables nonessential motion and damping;
keyboard navigation, focus order, labels, status announcements, and exact
target activation remain fully usable. Accelerated and linear modes are two
presentations of the same validated identities, not two semantic sources.

## Exact acceptance expectations

Qualification uses one frozen compatibility tuple and produces durable,
content-sanitized evidence for every row below. Every mandatory row passes with
zero skips on the owner-approved OS/browser envelope. Unit tests or an emulated
DOM cannot substitute for the required real-browser and installed-artifact
observations.

Two reattachment subcases use a separate source-unit evidence tier. Stable
Safari on the supported numeric-loopback secure context provides WebCrypto,
and the frozen W3C surface has no honest pre-navigation disablement hook. A
full production relaunch also reserves a fresh Shell port, so it cannot expose
the prior same-Origin record to the new Core generation. The gate runs the
unavailable-WebCrypto and exact same-Origin generation-close branches as
frozen-source unit conformance and records each digest plus the combined count
separately. Caller assertions, browser-global mutation, injected browser
evidence, or a stable-port test seam cannot satisfy them; every other
reattachment condition remains an installed-product real-Safari observation.

The fixed runner records immutable private start/evidence/finish records for
each named row in order. A bounded, content-sanitized failure record identifies
the current and last-completed row without becoming pass evidence. The closed
success result binds the exact diagnostic-tree digest; the outer release runner
revalidates that tree before publishing dedicated `web_shell_details`. The
independently selected reviewer receipt follows
[`web-shell-accessibility-owner-review-v1.schema.json` · Source only](schemas/web-shell-accessibility-owner-review-v1.schema.json);
the repository template and trust anchor are deliberately unassigned and
cannot satisfy the gate. The reviewer, who is distinct from the artifact
preparer, captures exactly one ordinary-motion and one reduced-motion session
with the fixed repository probe under the reviewer's genuine macOS settings,
then signs the content-free canonical receipt with the purpose-specific
OpenSSH Ed25519 key described in the
[accessibility review runbook · Source only](0.1.0-web-shell-accessibility-review.md).
The key is not Ivan's login key, a server key, or a gate-owned private key. The
gate additionally owns one disjoint direct Safari session and verifies the
detached signature against the owner-pinned reviewer principal and public key.
Media emulation, browser-global mutation, duplicate session identities, or an
unsigned checklist cannot satisfy this row.

| Gate | Mandatory pass condition |
| --- | --- |
| Artifact custody | Clean locked build, dependency and notice inventory, repeat-build asset-tree digest equality, verified production package, and mismatch-before-launch negatives all pass. Ordinary launch succeeds without user-installed Node, npm, TypeScript, or Vite. |
| Static server and proxy | Installed artifact passes loopback/Host/upstream validation, traversal/symlink/non-regular-file and method negatives, MIME and SPA routing, cache and security headers, exact API method/query/body/stream forwarding, bounded disconnect, and sensitive-header/log leak checks. |
| Initial authority | A real browser captures both handoffs once, scrubs the complete fragment before render or network, redeems in order, proves `no-store`, retains bearer and presenter material only in memory, and fails closed for missing, duplicate, malformed, expired, replayed, wrong-Origin, and wrong-generation cases. |
| Reattachment | Installed-product real Safari stores only the allowed non-extractable reattachment record, signs a fresh bounded proof, rotates once, restores fresh memory-only command/presenter material, preserves absolute expiry, fails closed for replay, stale record, genuine unavailable storage, and Origin mismatch, and proves full restart requires a new handoff. Unavailable WebCrypto and exact same-Origin generation-close rejection pass only through the separately identified frozen-source unit-conformance evidence above. |
| Onboarding | From a disposable blank home, explicit local-sources-only and explicit registry-probe choices are separately exercised; the selected supported provider generation becomes usable without implicit network access, secret redisplay, or conflating inference and embedding defaults. |
| System | Real-browser flows prove bounded health, lifecycle phases, settings CAS, registry identity/revision checks, catalog-browse-only labeling, and all three distinct profile families. Stale and ambiguous commands reconcile without automatic mutation retry. |
| Durable sessions | A real browser creates, submits, navigates away, reloads, reattaches, and reconstructs the exact non-archived session and terminal text. Rename, archive, restore, tab close, cancellation, hard Core restart, and ambiguous-response reconciliation preserve the ADR-134 state machine and never redispatch uncertain work. |
| History and attachments | The exact leaf/history grant conjunction, revoke separation, closed history selection, attachment import/select/confirm/materialize path, contextual provider compatibility, and negative no-confirmation/no-authority/unsupported-media/drift paths pass without silent omission or fallback. Evidence scans contain no content bytes. |
| Live activity | A real streaming provider emits genuine deltas and bounded sanitized activity; reconnect cursor replay, buffer loss, stream failure, cancellation fence, final-message reconciliation, and process-generation loss prove that transient activity never becomes completion or durable content. |
| Spatial semantics | The pinned provider returns validated cross-session targets; current/refreshing/degraded/unavailable transitions, invalidation fencing, exact target navigation, empty/malformed/provider-loss cases, and no-fabrication rules pass. One fresh ordinary-motion installed-product Safari session proves default linear mode, explicitly activated full Spatial mode, exact complete native Related parity independent of capped decoration, keyboard operation, bounded Exit restoration, and genuine acceleration-loss fallback. The row separately revalidates and digest-binds the current independently signed reduced-motion fixed-probe evidence proving forced-linear entry prevention and the same complete Related parity, without duplicating Accessibility's signed-session records. |
| Accessibility | One gate-owned direct Safari run plus exactly two independently signed reviewer runs under genuine ordinary-motion and reduced-motion macOS settings prove the default linear transcript, exact one-for-one native-DOM Related/Spatial target fallback, visible focus, status announcements, modal focus containment/restoration, target navigation, bounded exit from full Spatial mode, and continued linear operation when acceleration is unavailable. The closed signed checklist binds the exact artifact, compatibility, Safari, and fixed-probe-source digests; every item passes, all three session identities are disjoint, self-review is rejected, and a skipped manual path fails the gate. |
| Privacy and recovery | Browser storage, cache, logs, process arguments, diagnostics, artifact contents, and evidence are scanned for credentials, secrets, prompts, history, attachments, live activity, and provider bodies. Core loss, Shell loss, browser closure, failed startup, and forced shutdown leave no unauthorized retry or orphan listener/child. |
| Compatibility closeout | The gate freezes and proves the exact Shell artifact, server/runtime, integration-document digest, Core/plugin tuple, OS/browser binary, accessibility review, and rollback selection. For `0.1.0`, the closed selection must be the digest-bound `unavailable_first_public_release` bootstrap record above; it permits same-release stopped-node recovery but no binary rollback. Public manifest publication and annotated-tag receipt closeout occur only after this gate and are deliberately outside it, avoiding a temporal dependency cycle. Any source or selected coordinate change invalidates the gate evidence and requires a new qualification. |

Passing focused frontend tests, building `dist`, or serving the development
Shell is R&D evidence only. Production readiness may be claimed only after the
installed-artifact matrix above is incorporated into the frozen release
workflow and its canonical qualification succeeds.
