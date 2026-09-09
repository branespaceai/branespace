# ADR-160: OAuth Connection Authorization And Reauthorization Lifecycle Boundary

Date: 2026-09-06

## Status

Accepted

Normative companion: docs/adr/companions/2026-09-06-oauth-authorization-v1-contract.md

Amends: ADR-004, ADR-007, ADR-012, ADR-028, ADR-034, ADR-040, ADR-042, ADR-064, ADR-074, ADR-159

Builds on ADR-003, ADR-010, ADR-016, ADR-023, ADR-079, ADR-117, ADR-118, ADR-137, ADR-139, ADR-162, and ADR-164.

Accepted jointly with ADR-159 on the owner's instruction to implement the
reviewed tools/MCP plan. The joint change includes both companions, reciprocal
metadata, spine, security disclosure, and executable invariants. Architecture
acceptance is distinct from implementation evidence and release qualification.
The complexity review extracted mechanical detail and retained one durable
authorization choice here, below 300 lines.

## Context

On 2026-09-09, inert `connection_authorization_declarations` were placed in the
owning manifest, independently of type digests. Discovery freezes them; host
validation and exact activation precede catalog publication, including for
connection-only plugins. No runtime loading or effect authority is added.

Remote MCP and typed integrations need expiring, rotating authorization.
ADR-074's static-secret connection lifecycle cannot also mean that an external
authorization is ready. Browser ceremonies race with restart, connection edits,
refresh, and disconnect. Separate token writes can tear a credential set;
automatic refresh/replay after 401 can duplicate an external effect.

The admission gate is met: these two consumers require a durable choice about
authorization identity, browser authority, custody, concurrency, and uncertain
settlement. Host coordination, plugin-owned authorization, and deferral have
materially different tradeoffs independent of a provider or token endpoint.

## Decision

### Independent authorization, fixed protocol ownership

Core owns one external-authorization lifecycle for an exact connection. Its
event-backed brane, operation branes, typed relations, lease, custody inventory,
and pointer metadata are canonical facts with rebuildable projections. Existing
connection `active | disabled | deleted` lifecycle is unchanged. Authorization
does not grant a capability, select a Profile, approve an effect, permit model
egress, or prove a provider current. These gates remain conjunctive.

Typed-resource clarification (2026-09-09): the endpoint is a read-only context property. Closed
dispatch commitments precede token release in existing Agent facts or the ordinary capability trace family.
Both lanes require raw and normalized admission before settlement or disclosure; neither creates a substitute Run.

Clarification on 2026-09-08: a canonical event introducing a validated metadata
record carries that complete closed record as well as its digest. Replay
recomputes the digest and checks the event's repeated coordinates. A digest
alone cannot reconstruct registration, approval, validation, binding, pointer,
or trace metadata. This clarifies the existing event-backed ownership; private
protocol material and raw remote documents remain outside the journal.

Same-date companion clarifications close the standard public membrane and
deterministic candidates, preserving complete evidence, independent host
validation and the exact private/public result pair. Registration/provenance
and both selection variants retain monotone slots, immutable choice identity,
presenter/snapshot provenance and exact historical relations. Empty slots,
publication replay, inspection and repair never revive currentness or authority.

The sole inert profile retains its separate activated owner. Pure adapter
descriptors, acyclic runtime commitments and normalizers publish atomically;
runtime registration supplies no effect context. Discovery still requires the first
consumed approval, its explicit adapter choice and complete reserved attempt.
Both approvals use one protocol-neutral state graph. Exclusive writer
generations cannot be stolen on deadline; mechanical records supply no consent.

Metadata invocation, reservation/dispatch CAS and terminal trace close one
attempt per role, including failures and uncertain acknowledgements. The
pre-I/O marker, bounded GET, TLS identity and exact public-address/DNS/read
policy are rechecked before dispatch; neither a caller's arbitrary policy
digest nor a reentrant operation stage grants an effect. Resource/endpoint
commitments remain deterministic exact-ancestor projections. Host-issued
terminal options, rendering and attempt commitments require the controlling
terminal's decision; historical readback never restarts discovery.
The issuer-evidence amendment on 2026-09-08 replaces the effect-journal's
underspecified identical scopes for both reads: the second scope also seals
the complete candidate record, protected-resource projection and exact issuer.
Its reservation embeds the closed normalized evidence and joins the first
read's successful trace. This makes the already required issuer ancestry
replayable. Raw documents and unknown extensions remain outside the journal;
the trace itself still contains no response data. Missing prototype evidence
is rejected, never reconstructed from a mutable cache or a new network read.
The standard-server clarification applies the fixed profile to RFC metadata
defaults and explicit PKCE/client-authentication support. Advertised scope
lists remain incomplete descriptions; the local registration governs requests.

The proof-lifetime amendment on 2026-09-08 resolves the previously unassigned
consumer of issuer-proof expiry: it bounds consumption of the second approval.
That approval freezes the exact validated evidence for its bounded ceremony.
Published generations retain the proof as historical lineage; its old admission
timestamp is not a recurring reconnect timer. Existing local-parent drift,
credential expiry, exact scopes, maintenance grants and network fences still
govern readiness and refresh. This preserves the already chosen same-generation
maintenance behavior without renewing consent or rediscovering metadata.

The kernel owns protocol-neutral identities, states, transition and CAS rules,
lease reservations, custody metadata, and ports. It contains no OAuth, browser,
endpoint, token, or PKCE vocabulary. The activated first-party plugin
`ai.branespace.core.connections` owns OAuth profiles, four exact public packages,
standard protocol construction/parsing, and fixed handlers. App services compose
runtime, transactions, vault, approved transport, and presenter proofs without
owning lifecycle rules.

The four dedicated capabilities are OAuth metadata read, browser launch, code
exchange, and token refresh. The first two have fixed high risk; credential
mutations have fixed critical risk. Metadata/launch/exchange use one-shot local-
operator initiator envelopes. Refresh has the sole active manifest-declared
caller `ai.branespace.core.connections` and its exact five-field maintenance
grant. Generic invocation and payload tracing reject all four. Each admitted
effect has a dedicated metadata-only causal trace.

Fixed first-party providers receive effect-affine private wrappers, four
specific sealed transport methods, and a one-use private result sink. Public
requests/results contain operation coordinates and commitments, never protocol
payload or credential bytes. Plugin success cannot publish a credential; the
host independently validates custody and settlement. This first-party secret-
handling code is part of the trusted computing base.

### Trusted registration and two approvals

Authorization Code plus PKCE is the sole v1 profile. It requires one exact RFC
8707 resource on authorization, exchange, and refresh, plus advertised RFC 9207
support and exactly one matching issuer on every callback, including errors.
Unsupported providers remain non-ready without an adapter exception.

Client registrations are host-validated immutable event-backed records from
an exact connection-owner plugin declaration or an explicit controlling-terminal
operator ceremony for a custom source. Registration fixes issuer, resource
constraints, client class/id, exact callback, authentication, scope ceiling,
endpoint field, and provenance. No remote discovery, Shell form, or HTTP caller
can create client identity. Registration is independent of a source's downstream
explicit selection.

Stable slots separate registration lineage from release/source revisions. One
exact-CAS publication fact atomically supersedes that slot's prior current
record. Every event prefix has at most one current record per slot. Standalone
retirement targets one exact current record. History and custody persist.
Source, registration, selection, resource/endpoint binding, observations,
issuer proof, and authorization form an acyclic commitment graph.

Connect/Reconnect requires two distinct approvals. The first authorizes only
bounded public metadata discovery. Core preserves the complete candidate set
and proves exactly one registration-constrained issuer using deterministic
discovery and exact matching. The second presents those results and authorizes
browser navigation, exchange, and the proposed same-scope maintenance grant.
Neither approval substitutes for the other. An explicitly selected pure
metadata adapter may normalize bounded public documents but cannot select an
issuer, invent endpoints, access secrets, or perform network effects.

Web decisions use phase-specific authenticated presenter proof bound to exact
rendering, operation revision, evidence, Origin, session, nonce, and expiry.
HTTP bearer authority is not consent. CLI decisions require the controlling
terminal. ADR-162 renewal cannot resurrect expired/invalidated approval;
independent transport loss is neither denial nor expiry.

### Browser state and exact resource fences

State and PKCE are privately bundled before releasing the authorization URL.
The pending ceremony survives restart. Callback handling requires exact state,
single issuer validation, pending generation, and one-use CAS before exchange.
The exact callback is the only bearer exception. Its fixed no-store/no-referrer
completion page clears browser history coordinates and echoes no state, code,
or diagnostics. Cancellation/restart is permitted only while Core proves no
exchange bytes left. Later uncertainty uses local inspection/reconciliation,
never repeated exchange.

OAuth control plane, typed bearer data plane, and MCP data plane use separate
strict public-HTTPS policies. Each validates all approved public A/AAAA answers,
pins IP and TLS identity, and rejects private/mixed/changed answers, redirects,
ambient proxies, and unsealed targets. Resource and endpoint must have the exact
canonical origin and equal or slash-descendant path; string-prefix, origin-only,
or plugin-invented audience proof is insufficient.

Only two exact-instance credential contexts are admitted: an already-admitted
same-plugin typed protected-resource provider or ADR-159's normalized cross-
plugin MCP gateway. Both bind connection, profile, registration selection,
resource/endpoint, authorization generation, provider/package, operation,
deadline, network policy, and currentness. A durable one-use dispatch marker
must succeed before credential release or any bytes. Typed access is one Bearer
request to the sealed target; no arbitrary header, URL, credential selector,
vault reference, or generic secret accessor is exposed.

### Bearer-recipient trust and response admission

`connection.bearer_response_guard.v1` applies to every new static/OAuth bearer
MCP catalog/invoke response and OAuth typed protected-resource response. The
trusted presenter and host policy explicitly accept the exact recipient into
the credential-confidentiality TCB. Remote content remains untrusted for
instructions. Exact-token and fixed reversible-wrapper scanning of bounded raw
and normalized responses is defense in depth, not proof against a malicious
recipient or arbitrary encodings.

Clarification on 2026-09-07: the finite comparison policy decodes each supported
wrapper in one independent pass over the original bounded bytes. JSON byte
escapes and percent escapes map to single bytes; numeric HTML entities map
Unicode scalar values to UTF-8. It never chains passes or normalizes arbitrary
remote content. The companion fixes malformed-input handling and vectors;
these checks grant no release authority and retain the same confidentiality
limitations.

Clarification on 2026-09-08: the companion fixes the existing guard-policy
digest preimage and static-MCP host-only raw/normalized admission commitment.
Neither digest is a credential derivative or independent release authority;
the exact live context and recipient acceptance remain mandatory. OAuth's
credential-use fence and revision joins are unchanged.

The private raw-response handle and normalized result digest join in one
host-only response-admission commitment before catalog/result custody,
projection, ordinary caller release, presentation, or model egress. Reflection
rejects material and atomically invalidates exact recipient acceptance. It
records only `credential_reflection_blocked`, not matched bytes. This guard
never proves absence of an effect. Automatic retry/refresh cannot repair
acceptance. OAuth repair requires full two-stage reauthorization and a new
generation followed by rebind/regrant; static MCP requires explicit fresh
recipient acceptance over the revalidated credential binding.

ADR-159's 2026-09-08 static-recipient clarification fixes that existing MCP
acceptance as an event-backed brane and closes its revision/proof metadata,
including its separate generation-bound Web recipient-review signature.
It introduces no OAuth same-generation repair or replacement acceptance path.

### Durable credentials, concurrency, and recovery

States are exactly `absent`, `authorizing`, `ready`, `refreshing`,
`action_required`, `disconnected`, `revoked`, and `outcome_unknown`. Readiness
is a separate content-free recomputation and reads no token. A ceremony retains
its exact predecessor and all unresolved quarantine. Known-no-effect failure
or cancellation returns to that predecessor. Replacement from unknown cannot
erase uncertainty until a newly admitted generation commits. Only provider-
proven revocation means revoked. Only proved deletion of all local custody
means disconnected; neither makes a remote-revocation claim.

Pending and credential bundles use only ADR-074's writable OS vault at private
deterministic coordinates. There is no env/plaintext fallback, public SecretRef,
field-at-a-time token mutation, or secret-bearing event. Reserve custody before
each write; inventory spans every generation, pending bundle, candidate,
current/superseded revision, quarantine, and unproven deletion. Publication
requires a complete immutable bundle, an eligible validation fact, and exact
local pointer/event CAS. Unproved cleanup stays inspectable.

All writers—authorization, refresh, reconciliation, and disconnect—share one
durable revision-fenced mutation lease. Resource credential-use and refresh
publication serialize: a dispatch winner retains its revision until settlement;
a refresh winner invalidates stale contexts before token release. Crash or
unknown settlement retains the fence for explicit reconciliation, never guessed
timeout release. Disconnect fences new use, cannot overtake in-flight mutation,
and proves removal of the entire custody inventory.

Refresh is proactive, pre-dispatch, and single-flight only. It preserves the
authorization binding only if every public binding and the exact effective
scope set remain equal. An omitted refresh token inherits only within that
same unchanged generation; exchange never inherits. A complete scope-change
candidate is quarantined and requires action; unprovable post-dispatch outcome
stays unknown. Neither 401/403, headers, plugin claims, nor OAuth error prose
authorizes reactive refresh, scope step-up, or tool replay.

Reconciliation is local-only: recognize an already-published exact bundle,
publish an eligible validated candidate under original preconditions, or abandon
a proved-undispatched operation with no candidate. All other cases remain
quarantined/unknown. It cannot manufacture validation or repeat a token request.
Reauthorization prepares a new Run with explicit Profile rebind/regrant; v1
has no same-Run pause/resume.

Only two closed versioned plugin API leaves expose exact packages, pure adapter,
effect context/transport/sink, and protected-resource context. They expose no
coordinator, general network client, storage writer, reusable token response,
vault, or dispatcher. Existing direct typed static-secret calls remain unchanged
and are not eligible new function tools.

## Alternatives Considered

- Per-integration OAuth ownership spreads browser, custody, durable state, and
  retry authority across incompatible plugins.
- Automatic dynamic client registration lets remote output establish trusted
  client identity, callback, and refresh authority.
- Refresh-and-replay after 401 may duplicate effects and cannot safely resolve
  rotating credentials.
- Deferral preserves static-only connections but leaves both consumers without
  a coherent expiring-authorization lifecycle.

## Consequences

OAuth serves typed and MCP tools with explicit reconnect and consistent
recovery. Protocol mechanics remain plugin code in a fixed first-party trust
boundary; durable authority and custody remain host-owned. The cost is strict
compatibility, two approvals, private bundles and leases, and conservative
uncertainty handling. The companion fixes schemas, limits, transitions,
endpoint rules, and vectors. V1 excludes dynamic registration, device/password
grants, token exchange, passthrough, remote revocation, account sync, private
endpoints, and same-Run continuation.
