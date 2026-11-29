# ADR-160: OAuth Connection Authorization And Reauthorization Lifecycle Boundary

Date: 2026-09-06

## Status

Accepted

Owner-approved in-place amendment, 2026-11-16, coordinated with ADR-159/175: saved-binding, catalog and OAuth ceremony
derivations may consume explicit prompt-owned change proofs, replacing the 2026-11-12 host-only/separate-read restriction.
Catalog expiry and credential deadlines remain binding. Catalog reservation, credential-refresh gates, plugin callbacks,
bearer releases, vault reads, token requests and response admission read their direct authorization rows fresh. Other
unchanged facts follow ADR-175's proof rule and its owner-approved 2026-11-18 native visit amendment; custody checks and public plugin edges remain unchanged.
Human waits, rollback and prompt completion discard observations; no retained derivation alone grants an effect or release.

Normative companion: docs/adr/companions/2026-09-06-oauth-authorization-v1-contract.md

Amends: ADR-004, ADR-007, ADR-012, ADR-028, ADR-034, ADR-040, ADR-042, ADR-064, ADR-074, ADR-159

Builds on ADR-003, ADR-010, ADR-016, ADR-023, ADR-079, ADR-117, ADR-118, ADR-137, ADR-139, ADR-162, and ADR-164.

Accepted jointly with ADR-159 on the owner's reviewed tools/MCP instruction, including both companions, reciprocal
metadata, spine, security and invariants. Acceptance is separate from implementation evidence and release qualification.
The companion holds mechanics; this ADR holds one durable authorization choice.

Owner-approved 2026-09-11 amendments admit reviewed public-client registration, standard MCP discovery/ issuer
validation, provider-consent unnamed scopes and host-terminal catalog rejection with context closure. They replace fixed
discovery/pre-registration and indefinite ordinary-use holds; the rules below and companion retain named/refresh scope
fences, unfinished dispatch, reflection and exact public packages. Owner-approved 2026-09-29: an explicitly empty
registration choice without previous scopes remains unnamed despite discovery/refresh opt-in. Reviews record the rule;
historical approvals retain their meaning. Named defaults/previous grants retain fresh consent and refresh's fixed set;
the Shell exposes the choice and closed scope-mismatch reason, never blind retry. Owner-approved 2026-09-16: proved
OAuth MCP host-custody closure may release ordinary use without resolving an unknown effect. Active custody, reflection
and unknown token mutation retain their fences; historical recovery needs exact owner quiescence, never elapsed-time
inference. Owner-approved 2026-09-28: discard `Set-Cookie` fields unread without rejecting their repetition; other
repeated/folded fields rejected under that amendment. On 2026-11-30 the owner amended the rule
for unused response fields. Core validates the syntax and byte limits of every header line, then
discards fields it does not interpret before checking duplicates. The four media and framing
fields stay single-valued. Repeated `WWW-Authenticate` keeps its challenge-list rule. Folded
lines remain invalid. This handles ordinary repeated list fields without changing authority,
cookie handling, the transport policy digests or the exact scopes of a reviewed request.
Amended by ADR-175 on 2026-10-31 with owner approval: operation-owned raw facts and closed storage commands
replace helper-owned observations;
fresh boundary authority, exact receipts and uncertainty remain. The companion fixes the direct-operation schedule and
conditional refresh confirmation substitution.

## Context

On 2026-09-09, inert `connection_authorization_declarations` entered the owning manifest, independently of type digests.
Discovery freezes them; validation and activation precede catalog publication, including for connection-only plugins.
This grants no runtime or effect authority.

MCP and typed integrations need expiring authorization independently of ADR-074's connection lifecycle. Browser
ceremonies race with restart, edits, refresh and disconnect; separate token writes can tear a bundle. Automatic
refresh/replay after 401 can duplicate an external effect.

The admission gate is met: these two consumers require a durable choice about authorization identity, browser authority,
custody, concurrency, and uncertain settlement. Host coordination, plugin-owned authorization, and deferral have
materially different tradeoffs independent of a provider or token endpoint.

## Decision

### Standards interoperability amendment (2026-09-11)

The fixed first-party OAuth implementation follows MCP 2026-07-28's baseline authorization requirements. Reviewed
discovery supports a bounded unauthenticated resource challenge, its advertised resource-metadata URL, resource
path/root fallbacks, and the RFC 8414/OpenID Connect issuer discovery sequence. Each network destination is derived from
the saved source, selected issuer or validated public evidence under the same registered capability and live approval.
Exact retrieval provenance remains inspectable; no redirect, credential, private-address or unbounded network authority
is introduced.

Registration prefers an existing client bound to the selected issuer, then a validated operator-controlled HTTPS Client
ID Metadata Document when advertised, then public dynamic registration. The local browser application declares native
application type. Multiple advertised issuers require an explicit local choice; credentials and registrations are never
reused across issuer identities. Manual public-client setup remains available through the same reviewed UI. An explicit
client-settings change uses the existing immutable registration slot CAS; old setup history stays readable and supplies
no renewed authority. New runtime contributions and dispatches require the current schemas and packages.

RFC 9207 validation follows the server's authenticated metadata: an advertised issuer parameter is mandatory; any
supplied issuer must match exactly, including on errors; absence is allowed only when support was not advertised. The
selected issuer, PKCE verifier and state remain bound to the same pending ceremony. Issuer identifiers retain their
exact string spelling. Root HTTPS resources are valid; the HTTP wire sends `/` for an empty path without changing that
identity.

Validated scope challenges are permission requests, never authority. The user may review expanded scopes in a new
authorization ceremony that preserves previously granted scopes. No challenge silently grants permissions, refreshes a
credential, resumes a Run or replays an uncertain tool effect. Hosted client metadata contains public application
identity and loopback callbacks only; publishing it is independent of private local conversation and credential data.

### Independent authorization, fixed protocol ownership

Core owns one external-authorization lifecycle for an exact connection. Its brane, operation branes, relations, lease,
custody inventory and pointer metadata are canonical event-backed facts with rebuildable projections. Connection `active
| disabled | deleted` remains independent. Authorization grants no capability, Profile selection, effect approval, model
egress or provider currentness.

Clarifications on 2026-09-08 and 2026-09-09 require complete closed records in the events introducing them, with
recomputed digests and repeated coordinates. Registration, selection, approval, validation, binding and trace history
must be replayable without private material, raw remote documents or mutable caches. Pure adapters publish atomically
under exact activation; runtime registration, historical decoding and expired approvals supply no effect authority.

The issuer-evidence amendment on 2026-09-08 seals the complete candidates, protected-resource projection and exact
issuer into the second metadata effect, joined to the first successful trace. Each role has one reserved attempt and
metadata-only settlement, including failures and uncertain acknowledgements. Approval, exclusive writer generation, live
source/runtime, exact destination, DNS, TLS, policy and pre-I/O dispatch CAS are rechecked before each effect. The
companion fixes schemas, public membranes and presenter commitments.

The proof-lifetime amendment on 2026-09-08 bounds consumption of the second approval. It freezes validated evidence for
the bounded browser ceremony; proof expiry does not subsequently expire a published credential generation. Local-parent
drift, credential expiry, scopes, maintenance grants and network fences continue to govern readiness and refresh without
renewing consent.

The kernel owns protocol-neutral identities, states, CAS, leases, custody metadata and ports; it has no OAuth, endpoint,
browser, token or PKCE vocabulary. The activated first-party plugin `ai.branespace.core.connections` owns the profiles,
protocol construction/parsing and five fixed effect packages. App services compose runtime, transactions, vault,
transport and presenter proofs. Metadata read and browser launch have fixed high risk; code exchange, refresh and
reviewed client setup have fixed critical risk. Generic invocation and payload tracing reject all five. One-shot
local-operator envelopes gate the first four except refresh, whose sole active manifest caller is this plugin with its
exact five-field maintenance grant. Client setup uses signed reviews.

Fixed providers receive effect-affine wrappers, sealed transport and a one-use private result sink. Public messages
contain coordinates and commitments, never protocol payload or credentials. Host custody validation precedes
publication. Typed-resource dispatch commits in the existing capability trace; Agent dispatch uses existing Agent facts.
Both require raw/normalized response admission. This first-party secret-handling code is part of the trusted computing
base.

Operation owners share detached facts within each freshly observed authority boundary under ADR-175, never an allow
decision across plugin reentry, waits, effects or expiry. Changed evidence cannot rebase sealed identities. Closed
writers retain serialization, canonical events and recovery commits, followed by exact independent receipt
acknowledgement distinct from current authority. Pure response scanning may precede that writer; final admission or
reflection invalidation remains atomic with settlement. The companion defines permitted observation sharing and the
proof required to replace refresh's precommit confirmation. Generic callback phases and Agent-specific authority retain
their own gates.

### Trusted registration and two approvals

Authorization Code plus PKCE is the sole v1 profile. One exact RFC 8707 resource binds authorization, exchange and
refresh; RFC 9207 follows the standards amendment above. Unsupported providers remain non-ready without an exception.

Client registrations are immutable event-backed records from a validated connection-owner declaration or an explicit
local operator ceremony. They bind issuer, resource constraints, client class/id, callback, authentication, requested
scopes, endpoint field and provenance. A form or remote document alone grants no client identity. The fixed
public-client setup capability performs reviewed discovery and then exact client configuration under two signed local
decisions. Its operation brane retains ancestry, runtime, approval and pre-dispatch facts. Repeated requests join it; an
unresolved registration dispatch is never retried. No client secret or registration-management token is requested or
persisted.

The 2026-11-30 owner-approved client-registration amendment binds each new dynamic registration review to
one current public-metadata adapter release. The operator chooses among multiple matching adapters. The
signed review names that adapter and the exact registration endpoint. Before registration dispatch, the
adapter must admit the protected-resource and authorization-server documents from this setup. Core verifies
the destination against that admitted server document and fences the same adapter release through dispatch.
An older review without this binding cannot authorize a new registration POST. Historical setup records
remain readable. This uses the existing two reviews, one-shot grant and uncertain-outcome rules.

Stable slots separate lineage from release/source revisions. Publication uses exact CAS to supersede at most one current
record atomically; retirement targets one exact record. History and custody persist. Source, registration, selections,
resource/endpoint binding, observations, proof and authorization remain acyclic. Registration publication is independent
of its downstream explicit selection. An empty requested scope set means the user chooses account permissions at the
provider, as the local browser review explicitly states. A successful exchange may publish the exact bounded scope set
returned from that consent. It supplies no later expansion authority: named requests still cap returned scopes, and
refresh remains pinned to the exact published set. A token response alone, without the consumed browser ceremony and its
current parents, grants nothing. Browser, exchange, refresh and tool gates still follow.

Connect/Reconnect requires two approvals. The first authorizes bounded public metadata discovery, preserving the
complete candidate set and proving one registration-constrained issuer. The second reviews those results, browser
navigation, exchange and the proposed maintenance grant. An explicitly selected pure adapter may normalize bounded
public documents but cannot select an issuer, invent endpoints, access secrets or perform effects. Neither approval
substitutes for the other.

Web decisions use phase-specific authenticated presenter proofs bound to exact rendering, revision, evidence, Origin,
session, nonce and expiry. HTTP bearer authority is not consent. CLI decisions require the controlling terminal. ADR-162
renewal cannot resurrect expired/invalidated approval; independent transport loss is neither denial nor expiry.

### Browser state and exact resource fences

State and PKCE are privately bundled before releasing the authorization URL. The pending ceremony survives restart.
Callback handling requires exact state, single issuer validation, pending generation, and one-use CAS before exchange.
The exact callback is the only bearer exception. Its fixed no-store/no-referrer completion page clears browser history
coordinates and echoes no state, code, or diagnostics. Cancellation/restart is permitted only while Core proves no
exchange bytes left. Later uncertainty uses local inspection/reconciliation, never repeated exchange.

OAuth control plane, typed bearer data plane, and MCP data plane use separate strict public-HTTPS policies. Each
validates all approved public A/AAAA answers, pins IP and TLS identity, and rejects private/mixed/changed answers,
redirects, ambient proxies, and unsealed targets. Resource and endpoint must have the exact canonical origin and equal
or slash-descendant path; string-prefix, origin-only, or plugin-invented audience proof is insufficient.

Only two exact-instance credential contexts are admitted: an already-admitted same-plugin typed protected-resource
provider or ADR-159's normalized cross- plugin MCP gateway. Both bind connection, profile, registration selection,
resource/endpoint, authorization generation, provider/package, operation, deadline, network policy, and currentness. A
durable one-use dispatch marker must succeed before credential release or any bytes. Typed access is one Bearer request
to the sealed target; no arbitrary header, URL, credential selector, vault reference, or generic secret accessor is
exposed.

### Bearer-recipient trust and response admission

`connection.bearer_response_guard.v1` applies to every new static/OAuth bearer MCP catalog/invoke response and OAuth
typed protected-resource response. The trusted presenter and host policy explicitly accept the exact recipient into the
credential-confidentiality TCB. Remote content remains untrusted for instructions. Exact-token and fixed
reversible-wrapper scanning of bounded raw and normalized responses is defense in depth, not proof against a malicious
recipient or arbitrary encodings.

Clarification on 2026-09-07: the finite comparison policy decodes each supported wrapper in one independent pass over
the original bounded bytes. JSON byte escapes and percent escapes map to single bytes; numeric HTML entities map Unicode
scalar values to UTF-8. It never chains passes or normalizes arbitrary remote content. The companion fixes
malformed-input handling and vectors; these checks grant no release authority and retain the same confidentiality
limitations.

Clarification on 2026-09-08: the companion fixes the existing guard-policy digest preimage and static-MCP host-only
raw/normalized admission commitment. Neither digest is a credential derivative or independent release authority; the
exact live context and recipient acceptance remain mandatory. OAuth's credential-use fence and revision joins are
unchanged.

The private raw-response handle and normalized result digest join in one host-only response-admission commitment before
catalog/result custody, projection, ordinary caller release, presentation, or model egress. Reflection rejects material
and atomically invalidates exact recipient acceptance. It records only `credential_reflection_blocked`, not matched
bytes. This guard never proves absence of an effect. Automatic retry/refresh cannot repair acceptance. OAuth repair
requires full two-stage reauthorization and a new generation followed by rebind/regrant; static MCP requires explicit
fresh recipient acceptance over the revalidated credential binding.

ADR-159's 2026-09-08 static-recipient clarification fixes that existing MCP acceptance as an event-backed brane and
closes its revision/proof metadata, including its separate generation-bound Web recipient-review signature. It
introduces no OAuth same-generation repair or replacement acceptance path.

### Durable credentials, concurrency, and recovery

States are exactly `absent`, `authorizing`, `ready`, `refreshing`, `action_required`, `disconnected`, `revoked`, and
`outcome_unknown`. Readiness is a separate content-free recomputation and reads no token. A ceremony retains its exact
predecessor and all unresolved quarantine. Known-no-effect failure or cancellation returns to that predecessor.
Replacement from unknown cannot erase uncertainty until a newly admitted generation commits. Only provider- proven
revocation means revoked. Only proved deletion of all local custody means disconnected; neither makes a
remote-revocation claim.

Pending and credential bundles use only ADR-074's writable OS vault at private deterministic coordinates. There is no
env/plaintext fallback, public SecretRef, field-at-a-time token mutation, or secret-bearing event. Reserve custody
before each write; inventory spans every generation, pending bundle, candidate, current/superseded revision, quarantine,
and unproven deletion. Publication requires a complete immutable bundle, an eligible validation fact, and exact local
pointer/event CAS. Unproved cleanup stays inspectable.

All writers—authorization, refresh, reconciliation, and disconnect—share one durable revision-fenced mutation lease.
Resource credential-use and refresh publication serialize: a dispatch winner retains its revision until known settlement
or the separate proved host-custody closure below; a refresh winner invalidates stale contexts before token release.
Crash or unknown settlement without that proof retains the fence for explicit reconciliation, never guessed timeout
release. Disconnect fences new use, cannot overtake in-flight mutation, and proves removal of the entire custody
inventory.

For catalog reads, a canonical terminal rejection proves that the host has ended this request's credential custody, not
that no network request or external effect occurred. The host closes its context before recording ordinary rejection;
that terminal fact permits a later independently admitted proactive refresh. A missing terminal fact remains fenced even
after timeout or restart. `credential_reflection_blocked` still retains its use fence and invalidates recipient
acceptance until explicit replacement. Replaying existing terminal catalog rejections applies the same distinction; it
neither rewrites their outcomes nor automatically retries them.

The owner-approved 2026-09-16 recovery amendment applies that separation to OAuth MCP tool use: a canonical host-custody
closure fact may release its ordinary use fence while the external result remains unknown. The fact joins the existing
invocation brane, exact dispatch, authorization binding and credential-use revision/fence. It proves the actual local
use has ended and cannot resume, either after synchronous provider-call cleanup and context revocation or through exact
old-owner quiescence. A cancellation request or closed flag during a running call is insufficient. Recording and
consuming this fact preserve the existing serialized writer/dispatch checks. Direct-capability unknown-use rules are
unchanged. No new lease, credential authority, tool settlement, result disclosure, Run resume or automatic retry is
introduced.

Normal host unwinding may record this cleanup automatically after actual closure. Explicit local recovery of a
historical orphan instead requires exact owner-generation quiescence and exclusion of resumed or concurrent use. Missing
evidence, timeout, a changed generation, process restart, or an absent in-memory owner alone does not prove closure.
Existing unknown Job/Run/Move and dispatch facts remain unchanged. Reflection still requires explicit recipient
replacement, and unknown token exchange/refresh remains subject to the stricter writer reconciliation below. Later
independent refreshes and calls retain all their ordinary live authority checks. The tradeoff is additional content-free
closure evidence instead of either permanent unrelated blockage or fabricated effect certainty; the cooperative
same-user trust model is unchanged.

Refresh is proactive, pre-dispatch, and single-flight only. It preserves the authorization binding only if every public
binding and the exact effective scope set remain equal. An omitted refresh token inherits only within that same
unchanged generation; exchange never inherits. A complete scope-change candidate is quarantined and requires action;
unprovable post-dispatch outcome stays unknown. Neither 401/403, headers, plugin claims, nor OAuth error prose
authorizes reactive refresh, scope step-up, or tool replay.

Reconciliation is local-only: recognize an already-published exact bundle, publish an eligible validated candidate under
original preconditions, or abandon a proved-undispatched operation with no candidate. All other cases remain
quarantined/unknown. It cannot manufacture validation or repeat a token request. Reauthorization prepares a new Run with
explicit Profile rebind/regrant; v1 has no same-Run pause/resume.

Only two closed versioned plugin API leaves expose exact packages, pure adapter, effect context/transport/sink, and
protected-resource context. They expose no coordinator, general network client, storage writer, reusable token response,
vault, or dispatcher. Existing direct typed static-secret calls remain unchanged and are not eligible new function
tools.

## Alternatives Considered

- Per-integration OAuth fragments browser, custody, durable state and retry authority across plugins.
- Unreviewed dynamic registration lets remote output establish client identity, callback and refresh authority.
  Accepted onboarding binds these to local review, fixed provider policy and independently validated evidence.
- Refresh-and-replay after 401 risks duplicate effects and cannot safely resolve rotating credentials.
- Deferral keeps static-only connections but gives neither consumer a coherent expiring-authorization lifecycle.

## Consequences

OAuth gives typed and MCP tools explicit reconnect and consistent recovery. Fixed first-party plugins own protocol
mechanics; the host owns durable authority and custody. Strict compatibility, two approvals, private bundles/leases and
conservative uncertainty are the cost. The companion fixes schemas, limits, transitions, endpoints and vectors. V1
excludes confidential dynamic registration, device/password grants, token exchange, passthrough, remote revocation,
account sync, private endpoints and same-Run continuation.
