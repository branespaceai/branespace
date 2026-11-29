# OAuth Authorization v1 Contract

The owner-approved 2026-11-12 in-place amendment in ADR-160 governs bounded host-only observation reuse; all effect/disclosure checks in this contract remain fresh.

Date: 2026-09-06

Status: Accepted normative companion to ADR-160

This document fixes the mechanical contracts incorporated by ADR-160. It has
no independent architecture authority. Implementation and release eligibility
require separate conformance evidence. Existing published packages remain exact.

Owner-approved 2026-10-31 ADR-160/175 amendment: operation-owned observations and
fixed transitions below change host storage composition, not public package or
credential authority. Native admission and proof remain engine-specific.

## Contract rules

### Authorization Is Separate From Connection And Tool Authority

Branespace admits one host-owned OAuth authorization lifecycle for an exact
connection. The existing connection record and its `active | disabled |
deleted` state remain unchanged; a separate event-derived projection answers
whether its external authorization is usable.

OAuth proves that the user authorized a client to present a token to an exact
external resource. It does not grant a Branespace capability, approve a tool
effect, select a profile, permit result egress to a model, or make a provider
current. Every invocation still revalidates connection lifecycle, OAuth
authorization, provider binding, capability contract, policy, grant, and
operation authority independently.

Profiles and operations bind an exact connection id and binding digest. A
global default or type cannot select among accounts or workspaces.

The kernel owns only protocol-neutral external-authorization identities,
states, transition validation, operation/lease reservations, custody-inventory
metadata, and ports. The activated first-party connections plugin owns OAuth
profiles, public contract packages, standard wire semantics, and the fixed
effect handlers. Transport-neutral app services compose plugin runtime,
transactions, vault and network adapters, presenter proofs, and kernel services;
they do not define lifecycle transitions. Browser, endpoint, PKCE, token, and
OAuth error vocabulary never enters kernel contracts.

### Durable Authorization And Operation State

One `ConnectionAuthorization` is keyed by exact connection and authorization
identity. Its safe binding coordinate contains:

```text
connection id and connection-binding digest
authorization profile and version
canonical protected-resource URI
fixed audience mechanism and single-resource-indicator digest
validated issuer
protected-resource metadata digest and complete authorization-server-candidate-set digest
authorization-server selection-proof digest and authorization-server metadata digest
client-registration-selection coordinate and digest
selected client-registration coordinate and digest
optional typed protected-resource-compatibility facet digest
exact adapter-selection and currentness-seal digest
OAuth network-binding digest
protected-resource endpoint-binding digest
normalized granted-scope set
optional validated principal/account digest
authorization generation and binding digest
```

The bearer-response-guard policy and recipient-confidentiality-acceptance
revision are deliberately not inputs to that authorization binding. They are
independent, operation/disclosure-side currentness parents committed by the
applicable profile scopes, protected-resource contexts, response-admission
state, and release seals. Invalidating recipient acceptance therefore blocks
or restales those descendants without itself fabricating an OAuth
authorization-generation change; routine credential refresh cannot make an
invalid acceptance current. V1 deliberately exposes no standalone same-
generation OAuth recipient-reapproval ceremony: OAuth repair reuses the full
two-stage explicit reauthorization path, which legitimately commits a fresh
credential and authorization generation before fresh recipient acceptance and
dependent rebind/regrant. Static-Bearer remote MCP instead uses ADR-159's
explicit fresh catalog/profile recipient-acceptance path over its revalidated
connection and credential binding.

It contains no token, authorization code, PKCE verifier, raw state, nonce,
cookie, header, response body, endpoint diagnostics, provider error text, or
public secret reference.

The authorization is an event-backed brane of type
`connection.authorization.oauth.record.v1`, related to its connection by
`connection.authorization.oauth.connection.v1`. Canonical source
`kernel.connection_authorizations.oauth` owns closed metadata-only event
families for operation reservation/stage, lifecycle transition, binding
publication, credential-pointer digest publication, quarantine, and proven
disconnect. Authorization, refresh, reconciliation, and disconnect attempts
are operation branes related to that authorization. Mutable authorization,
operation, lease, current-pointer, quarantine, and readiness tables are
rebuildable projections; vault bundles remain private custody, not event
payloads. The frozen durable records, events, and replay rules below fix exact names,
schemas, CAS preconditions, replay rules, and relation cardinalities.

The authorization projection has these closed states:

```text
absent | authorizing | ready | refreshing | action_required |
disconnected | revoked | outcome_unknown
```

Authorization, reauthorization, refresh, reconciliation, and disconnect
attempts have their own durable operation identity, owner, expected connection
and authorization revisions, shared credential-mutation lease generation,
stage, expiry, idempotency commitment, and sanitized terminal outcome. At most
one live credential-mutation owner of any kind exists for an exact
authorization. Browser or Shell refresh can therefore rediscover a pending
ceremony, and Core restart can determine that an interrupted external mutation
is unresolved rather than silently beginning an overlapping one.

`action_required` means automatic recovery is not allowed
and a new explicit user ceremony is necessary. `disconnected` means an
explicit local command proved that Branespace credential custody was removed;
it makes no claim about remote state. `revoked` is reserved for an exact
provider result that proves the remote authorization grant was revoked. A
local disconnect, a generic `invalid_grant`, token expiry, or missing
credential cannot manufacture that claim. `outcome_unknown` means a
credential-changing external effect may have occurred without provable local
settlement. State combinations and transitions are closed and CAS-validated;
plugins cannot publish them as claims.

The admitted transitions are equally explicit: an authorized user ceremony
may move `absent`, `ready`, `disconnected`, `action_required`, `revoked`, or
`outcome_unknown` to `authorizing`, while the operation durably retains its
exact predecessor state and every unresolved quarantine. Cancellation, expiry,
or proven pre-dispatch failure returns `authorizing` to that exact predecessor;
it may settle as `action_required` instead only when the predecessor was not
`outcome_unknown` and the new known failure independently requires another
ceremony. A `ready` predecessor is admitted only as an explicit reauthorization
replacement under the credential-mutation lease; new protected-resource use is
fenced while it is `authorizing`, and a no-effect return to `ready` still
requires its old binding and credential revision to revalidate before later
use. A replacement attempt begun from `outcome_unknown` therefore returns
to `outcome_unknown` unless the replacement exchange actually commits a new
admitted generation and retains every unresolved predecessor in custody;
cancellation or failure cannot erase the earlier uncertainty or retire its
candidate. An eligible proven exchange that completes those conditions moves
`authorizing` to `ready`; only the
host refresh coordinator moves `ready` to `refreshing`; and a proven refresh
returns to `ready`. A complete but ineligible scope-change response moves
`refreshing`, or `authorizing` whose predecessor was not `outcome_unknown`, to
`action_required` with its candidate quarantined. The same response for a
replacement begun from `outcome_unknown` preserves `outcome_unknown` and both
the predecessor and new candidate quarantines. Missing, ambiguous, or
unquarantinable scope settlement moves it to `outcome_unknown`. Proven pre-dispatch refresh failure returns to the prior
`ready` binding only when that credential remains usable, otherwise it becomes
`action_required`. A proven local credential removal moves a fenced state to
`disconnected`, while only provider-proven revocation moves it to `revoked`.
Any possibly dispatched credential mutation without settlement moves to
`outcome_unknown`; only the closed reconciliation protocol, an explicit
reauthorization that commits an admitted replacement generation under a new
lease generation, or a proven explicit disconnect may leave that state.

Routine refresh produces a new private credential revision but preserves the
authorization binding digest only while the connection binding, authorization
profile, resource, issuer, client-registration selection and selected record,
adapter selection/currentness seal, protected-resource metadata, complete
authorization-server candidate set, authorization-server metadata, issuer-
selection proof, network binding, resource-endpoint binding, principal, and
granted scopes all remain exactly equal. It therefore does not
stale every saved profile. An explicit reauthorization, any accepted granted-
scope-set change including a reduction, principal change, connection, profile,
resource or issuer change, registration-selection or selected-record change,
adapter, protected-resource metadata, authorization-server candidate-set or
metadata, issuer-selection, network-binding, or resource-endpoint-binding
change, or an
unprovable replacement creates a new authorization generation and binding
digest. Refresh may publish only an exactly unchanged granted-scope set; it
never creates such a generation from a server-returned scope change. Existing
prepared work and grants do not silently follow any new generation.

Transient usability is a recomputed, non-canonical readiness overlay, not a
lifecycle state. Its closed states are `ready`, `authorization_required`,
`refreshing`, `user_action_required`, `disconnected`, `revoked`,
`temporarily_unavailable`, `drifted`, and `outcome_unknown`. It joins the last
event-derived lifecycle with the current connection, authorization profile,
adapter seal, client-registration selection and selected record, endpoint
projection and resource-endpoint binding, protected-resource metadata, complete
authorization-server candidate set, authorization-server metadata and issuer-
selection proof, credential presence and generation, network binding, catalog,
current bearer-response-guard policy and recipient-confidentiality-acceptance
revisions for every bearer-response release path, the binding’s actual granted
scope set, and independent capability grants.
Exact closed reasons
include adapter unavailable, adapter-currentness mismatch, registration or
selection missing, issuer evidence missing, conflicting or stale, endpoint or
audience mismatch, network binding stale,
credential missing, recipient acceptance missing, stale or reflection-fenced,
and scope or catalog mismatch. The overlay mutates no lifecycle, grants no
authority, substitutes nothing, and is never durable truth.

### Exact Authorization Contract And Registration Ownership

The exact public identities are:

```text
contract steward               ai.branespace.core.connections
activated first-party plugin  ai.branespace.core.connections
authorization profile          connection.authorization.oauth.authorization_code_pkce.v1
network binding                connection.authorization.oauth.network_binding.v1
typed resource network policy oauth_protected_resource_strict.v1
bearer response guard          connection.bearer_response_guard.v1
client-registration record    connection.authorization.oauth.client_registration.v1
registration declaration      connection.authorization.oauth.client_registration_declaration.v1
registration/source relation  connection.authorization.oauth.client_registration.source.v1
registration selection        connection.authorization.oauth.client_registration_selection.v1
issuer candidate set          connection.authorization.oauth.authorization_server_candidates.v1
issuer selection proof        connection.authorization.oauth.issuer_selection.v1
endpoint projection           connection.authorization.oauth.endpoint_projection.v1
resource/endpoint binding     connection.authorization.oauth.resource_endpoint_binding.v1
typed resource compatibility connection.authorization.oauth.protected_resource_compatibility.v1
candidate validation fact     connection.authorization.oauth.credential_candidate.validation.v1
refresh candidate validation  connection.authorization.oauth.refresh_candidate.validation.v1
public-metadata adapter facet connection.authorization.oauth.public_metadata_adapter.v1
adapter runtime contribution  connection.authorization.oauth.public_metadata_runtime.v1
adapter membrane              connection.authorization.oauth.public_metadata_membrane.v1
adapter request               connection.authorization.oauth.public_metadata.request.v1
adapter result                connection.authorization.oauth.public_metadata.result.v1
protected-resource context    connection.authorization.oauth.protected_resource_context.v1
private effect context         connection.authorization.oauth.effect_context.v1
private effect transport       connection.authorization.oauth.effect_transport.v1
private effect result sink     connection.authorization.oauth.effect_result_sink.v1
direct initiator               connection.authorization.oauth.initiator.v1
metadata discovery approval    connection.authorization.oauth.metadata_discovery_approval.v1
ceremony approval              connection.authorization.oauth.ceremony_approval.v1
Web presenter decision proof   connection.authorization.oauth.web_shell_presenter_proof.v1
dedicated effect invocation    connection.authorization.oauth.effect_invocation.v1
dedicated effect trace         connection.authorization.oauth.effect_trace.v1
runtime facade                branespace.plugin_api.runtime.connection_authorization_v1
```

The sole v1 authorization profile fixes
`audience_mechanism=rfc8707_single_resource` and
`issuer_response_validation=rfc9207_required`; neither is an adapter option.
Core requires exactly one RFC 8707 `resource` parameter whose value is the
canonical protected resource in the
authorization request, authorization-code token request, and every refresh
request, and requires RFC 9207 issuer identification on every authorization
success or error response. A provider that cannot satisfy either mechanism is
incompatible and non-ready in v1 rather than receiving an adapter exception.

The steward also publishes four separate ADR-117 capability packages:

| Capability | Risk | Effect | Authority scope | Grant class |
| --- | --- | --- | --- | --- |
| `connection.authorization.oauth.metadata.read` | `high` | `read_only` | `connection.authorization.oauth.metadata.scope.v1` | one-shot discovery |
| `connection.authorization.oauth.browser.launch` | `high` | `external_navigation` | `connection.authorization.oauth.browser_launch.scope.v1` | one-shot user gesture |
| `connection.authorization.oauth.code.exchange` | `critical` | `credential_mutation` | `connection.authorization.oauth.code_exchange.scope.v1` | one-shot ceremony |
| `connection.authorization.oauth.token.refresh` | `critical` | `credential_mutation` | `connection.authorization.oauth.refresh_maintenance.scope.v1` plus `connection.authorization.oauth.refresh.operation_seal.v1` | persistent same-scope maintenance plus one-use attempt |

Each capability has a same-named `.v1` contract and exact `.semantics.v1`,
`.request.v1`, and `.response.v1` package members, a distinct provider and
ADR-118 sidecar, and no generic OAuth dispatcher. The exact provider ids are
`ai.branespace.core.connections.oauth_metadata`, `.oauth_browser_launch`,
`.oauth_code_exchange`, and `.oauth_token_refresh`. They are runtime
contributions of the activated first-party
`ai.branespace.core.connections` plugin, which publishes the packages and
handlers itself; application composition never registers a provider on behalf
of an inert steward. This fixed plugin is part of the host TCB and is not
replaceable by an integration or user-installed adapter. Integration plugins
do not perform these authorization effects. Metadata, launch, and code-exchange
authority is derived from one explicit Connect or reauthorize command and
expires with that exact attempt. Refresh requires a separate durable,
revocable maintenance grant committed by the same ceremony for the exact
unchanged authorization generation and scope set. Disconnect, revocation,
generation change, or any scope-set change revokes it. A tool, MCP, connection,
adapter, browser callback, or OAuth readiness state supplies none of these
grants.

The four packages are excluded from ADR-034's generic invocation envelope and
trace. They use only the dedicated
`connection.authorization.oauth.effect_invocation.v1` path. That closed
envelope distinguishes either (a) one
`connection.authorization.oauth.initiator.v1` value fixed to
`local.node.operator` plus its trusted `local.cli | local.http` origin for the
three explicit one-shot effects, or (b) caller plugin
`ai.branespace.core.connections` with no invented command origin for automatic
refresh. An initiator is not serialized as a plugin caller and never enters
the generic permission table. The envelope additionally binds the exact
operation and lease generation, capability, selected provider/plugin/artifact,
package and risk, authority-scope digest, operation-seal digest, and deadline;
it contains no OAuth payload, endpoint response, code, verifier, credential,
or secret reference.

The one-shot branch requires ADR-023 command admission and ADR-040 presenter
authority but has two non-interchangeable host-owned approval records. Each has
the closed states `prepared | approved | consumed | denied | expired |
invalidated`; a presenter decision can only CAS `prepared` to `approved` or
`denied`, and the effect coordinator alone can later atomically consume an
approved record. The record is content-free and persists only its exact parent
commitments, presenter/proof digest, state, revision, deadline, and nonce.

For a Web Shell decision, the presenter submits one exact
`connection.authorization.oauth.web_shell_presenter_proof.v1` under its host-
issued memory-only presenter-session key. Its authenticated closed payload
binds target phase `metadata_discovery | browser_ceremony`, approval-record and
challenge ids, exact `approve | deny` decision, trusted-rendering and option-
snapshot commitments, actor, presenter fingerprint, local authority scope,
exact Origin, issued-at, expiry, one-use nonce, and domain-separated MAC. Core
consumes the nonce and CASes only the matching prepared record. The verified
controlling-terminal CLI branch records `local.cli` with a null Web-proof
digest. HTTP bearer, command idempotency, a raw Boolean, callback, plugin UI,
browser success, or a proof for another phase is never consent. Dropped HTTP,
tab, or CLI transport alone neither invalidates nor decides a record; only
independently proven presenter-session expiry/invalidation, denial, parent
drift, or deadline does.

The Web proof's exact fields are:

```text
schema_id, schema_version, phase, approval_id, operation_id, authorization_id,
approval_record_digest, challenge_id, trusted_rendering_digest,
options_snapshot_id, options_snapshot_digest, presenter_session_id,
host_generation_id, decision, fingerprint, actor_id, authority_scope,
shell_origin, issued_at_epoch_ms, expires_at_epoch_ms, nonce, mac
```

The schema version is the integer 1. The identity fields use the canonical
UUIDs of the prepared approval and active root presenter binding. Digest fields
are canonical SHA-256 commitments; the fingerprint is the first 16 hexadecimal
characters of the trusted-rendering digest. The nonce is the prepared approval's
64 lowercase hexadecimal characters. Timestamps are positive, exactly
representable millisecond integers, with at most 120,000 milliseconds between
issue and expiry. The proof window must be contained in both the approval and
presenter session windows; the host samples the OAuth wall clock at millisecond
precision. The HTTP Origin must equal the proof and active presenter Origin.

The MAC is HMAC-SHA-256 under that session's memory-only key over the schema id,
one zero byte, and canonical JSON of the complete proof excluding `mac`.
Its encoding is `hmac-sha256:` followed by 64 lowercase hexadecimal characters.
The stored proof commitment is H(the proof schema id plus `.digest`, complete
proof). Core verifies the prepared approval's full record digest, phase, option
snapshot, rendering, nonce, and exact presenter identity before consuming the
nonce and performing the approval CAS. This bounded CAS performs no network or
browser work and cannot reenter the presenter registry. A consumed nonce is
never restored after a failed or uncertain CAS.

The trusted Shell renders the exact host-provided ASCII display text as text,
checks H(the corresponding rendering schema, `{"display_text": text}`), and
signs only an explicit approve or deny action. It receives no pending secret,
authorization URL, callback state, verifier, or credential. The host can retain
at most 32 temporary review handles, each with at most 64 offered adapter
choices. These handles hold presentation and runtime context only; canonical
approvals and effect facts remain in the journal. An exact selection retry or
inspection can recover the current review after a lost response. Neither
inspection nor proof replay repeats discovery or browser launch. Each review
expires at its original deadline; closing the host releases its cooperative
owner while leaving canonical recovery facts intact.

The local HTTP disconnect action supplies the displayed authorization id,
authorization revision, and lease generation. The first writer checks all three
before requesting disconnect; subsequent cleanup remains bound to that exact
disconnect request. A stale request cannot touch a later authorization.
Cancellation names the current pending-callback operation, and reconciliation
names one exact operation. Both use the existing local recovery path and never
retry a token request. All these routes return only bounded, no-store status or
review metadata.

Before any metadata operation is admitted or dispatched, the explicit Connect or reauthorize
command creates one prepared
`connection.authorization.oauth.metadata_discovery_approval.v1`. It binds the
exact connection and resource, profile, selected registration and its single
issuer constraint, deterministic protected-resource and authorization-server
well-known candidate rules, selected metadata adapter, public-network policy,
bounded read count, presenter session, trusted rendering, option snapshot,
nonce, and deadline. Core atomically consumes its approved revision when it
starts only the finite discovery coordinator; that coordinator derives one
fresh metadata scope and operation seal per exact bounded GET. It cannot launch
a browser, exchange a code, mint a credential, or grant refresh.
The adapter-descriptor clarification distinguishes this effect admission from
ordinary trusted runtime registration: loading first-party code to publish its
inert profile, contracts and handlers supplies no operation context or metadata
I/O. Registration alone cannot enter either effect phase.

After discovery and deterministic issuer selection complete, Core creates one
prepared `connection.authorization.oauth.ceremony_approval.v1` over the
complete candidate and selected-issuer evidence, requested scopes, browser
destination, code-exchange effect, proposed maintenance grant, and the exact
resource-recipient confidentiality assumption plus bearer-response-guard
limitation. Core atomically consumes its approved revision with browser-launch
reservation and the bounded ceremony scopes. Only that consumed record may
derive browser-launch and code-exchange scopes and, after proven exchange, the
same-scope refresh-maintenance grant. It cannot authorize another discovery
generation. CAS loss or uncertain readback dispatches nothing; neither record
is a generic, reusable, or delegated capability. The refresh branch has the sole persistent
caller and grant holder `ai.branespace.core.connections`; its activated
manifest must declare that it requires
`connection.authorization.oauth.token.refresh`. Its durable scoped grant key
is exactly:

```text
caller_plugin_id: ai.branespace.core.connections
capability_name: connection.authorization.oauth.token.refresh
risk_class: critical
authority_scope_schema_id: connection.authorization.oauth.refresh_maintenance.scope.v1
authority_scope_digest
```

ADR-010's generic three-field grant remains unchanged; an unscoped generic
grant cannot satisfy this capability-specific key. No Agent, tool, adapter,
surface, or connection plugin may act as the refresh caller. Every effect
additionally consumes its own host-private seal:
`connection.authorization.oauth.metadata.operation_seal.v1`,
`connection.authorization.oauth.browser_launch.operation_seal.v1`,
`connection.authorization.oauth.code_exchange.operation_seal.v1`, or
`connection.authorization.oauth.refresh.operation_seal.v1`. The seal commits provider/plugin/artifact,
package, the exact initiator or caller branch, authority, operation, lease
generation, deadline, and nonce.

Every final dedicated attempt appends or atomically joins its authorization
operation to one metadata-only
`kernel.connection_authorization.oauth.effect.traced` fact validated as
`connection.authorization.oauth.effect_trace.v1`. It repeats only the closed
initiator-or-caller branch, operation, capability, provider/package/risk,
scope/seal digests, dispatch classification, sanitized terminal state, and
the two fixed Boolean fields `payload_persisted=false` and
`response_data_persisted=false`. Trace failure never
reinvokes an effect. ADR-160 amends ADR-034 to reserve all four package names for this path
and reject them before generic envelope or trace creation;
it does not add a generic host initiator.

Only those fixed first-party providers receive the private
`connection.authorization.oauth.effect_context.v1`. It releases exactly the
public network binding plus, by effect kind, the minimum state, code, verifier,
client authentication, or refresh credential required for that one request and
one `connection.authorization.oauth.effect_transport.v1` membrane and one-use
`connection.authorization.oauth.effect_result_sink.v1`. The fixed
first-party handler owns standard OAuth parameter construction, encoding, and
bounded response parsing. The host transport owns the actual DNS/TLS/HTTP or
browser effect and exposes only four effect-specific operations: fixed public-
metadata GET, exact authorization-URL launch, authorization-code token POST, or
refresh-token POST. Each method fixes its sealed endpoint, HTTP method,
redirect/TLS policy, allowed headers, form-field vocabulary, request digest,
response-size limit, deadline, and dispatch marker. It has no caller-selected
URL, method, header, proxy, redirect, retry, or general network operation.

Every ADR-117 effect-package request and response remains closed, serializable,
metadata-only JSON. A request carries only its exact operation, effect kind,
scope/seal commitments, deadline, and nonce. Before returning, the fixed
provider must submit its one operation-affine private result through the result
sink. That nonserializable value may contain only the bounded parsed metadata,
launch, code-exchange, or refresh material admitted for that effect. The sink
validates it immediately into host-private operation custody and returns one
opaque result-commitment digest. The public provider response contains only
the operation id, closed sanitized outcome, that digest, and fixed
`private_payload_serialized=false`; it contains no endpoint body, URL, code,
verifier, token, credential, client authentication, secret reference, or
private wrapper. Missing, duplicate, stale, or mismatched sink/response pairs
fail closed, and dispatch evidence independently decides no-effect versus
uncertainty.

The fixed handler necessarily receives operation-affine code/verifier or token
material and the bounded token response; this is an explicit first-party TCB
disclosure. The context, transport, and sink have no selector, general vault,
alternate URL, tool, model, event writer, or reusable credential access and are
revoked when the effect settles or becomes uncertain. The sink grants no read,
publication, or settlement authority. The coordinator independently validates
its private custody and performs vault-bundle settlement; a provider's public
success discriminator cannot publish a credential. This path is distinct from
the secretless public-metadata adapter and every integration provider and does
not widen ADR-117's static package schema.

The four canonical scopes are closed. The metadata scope seals the connection
and binding, configured canonical resource, deterministic well-known discovery
candidates, profile and adapter-currentness seal, registration selection,
selected record and its exact issuer, fixed audience and issuer-response
mechanisms, network-policy, resource-indicator, and resource-endpoint-binding
digests, metadata-discovery-approval digest, deadline, and nonce. Its closed `metadata_role` is
`protected_resource | authorization_server`: the first branch seals one exact
configured-resource-derived candidate and no observation descendant; the
second additionally seals the admitted protected-resource metadata and complete
authorization-server-candidate-set digests plus the exact selected issuer and
issuer-selection parent inputs. Impossible mixtures reject.
The browser-launch scope seals the exact pending attempt,
authorization endpoint and canonical parameter commitment, callback, state
digest, profile, registration selection and selected record, resource-endpoint
and resource-indicator bindings, expected issuer, protected-resource metadata,
complete candidate-set, authorization-server metadata and issuer-selection-
proof digests, ceremony-approval digest, and RFC 9207 requirement,
adapter, expiry, and initiating trusted presenter; it contains no raw
state or authorization URL. The code-exchange scope seals the connection,
attempt and state digest, resource, issuer, exact redirect, authorization and
token endpoints, requested scope set, profile, adapter, registration selection
and selected record, resource-indicator and resource-endpoint bindings,
protected-resource metadata, complete candidate-set, authorization-server
metadata and issuer-selection-proof digests, network policy, ceremony-approval
digest, deadline, and nonce; it contains no code, verifier, token, or secret
reference. The durable
refresh-maintenance scope seals the authorization id and generation, connection
binding, resource, issuer, exact token endpoint, unchanged granted-scope set,
profile, adapter, registration selection and selected record, resource-indicator
and resource-endpoint bindings, protected-resource metadata, complete candidate-
set, authorization-server metadata and issuer-selection-proof digests, and
network policy, plus the ceremony-approval digest from which maintenance
authority was derived. A fresh host-private refresh operation seal
adds the current credential revision, operation and lease generation, deadline,
and nonce. It is consumed once at dispatch and contains no credential value or
reference. Exact mismatch is denial with no fallback or substitution.

A token response's scope field is evidence, never authority. For code exchange,
Core defines the effective returned set as the canonical response scope set, or
the presenter-approved requested set when the standard response omits scope;
when the request names scopes, that effective set must be a subset of the exact
presenter-approved requested set. The 2026-09-11 sign-in repair amendment gives
an unnamed request its standard provider-consent meaning: the local review says
the user chooses permissions at the provider, and the returned set becomes the
exact granted set for this generation. This does not permit a named request to
expand, nor does it reinterpret a settled unknown attempt as success. The
consumed browser approval and all exchange/publication evidence remain required.
A narrower named grant can serve a protected-resource request after ordinary
capability and recipient checks pass. Readiness uses the exact granted set in
the binding. Any later maintenance grant is derived only for that set.
For refresh, the effective returned set is
the canonical response set, or the prior exact granted set when the standard
response omits scope; it must be a subset of the prior set, and only exact
equality is eligible for same-generation publication. V1 does not silently
publish a refresh-time reduction or mint a new generation or maintenance grant
for it.

A known, complete code-exchange response whose effective scope set is not a
subset of a named approved request (that is, it contains any unapproved scope), or
a refresh response whose set is not exactly equal to the prior granted set, is
never ready, published as current, or released to a consumer. Core writes the
complete candidate only to the private
quarantined custody inventory and settles the authorization `action_required`
with a closed scope-change reason; it mints no binding or maintenance authority.
If the returned scope evidence is absent where required, malformed, ambiguous,
or cannot be durably quarantined after dispatch, the authorization is
`outcome_unknown` instead. Neither branch retries the exchange or guesses from
the requested scopes.

Every effect reserves its durable operation, writes a metadata-only pre-effect
intent and dispatch fence, revalidates provider/package/scope/grant/currentness,
and consumes a fresh host-private operation seal immediately before the effect.
Metadata read and browser launch never inherit token-mutation authority. Code
exchange and refresh never inherit metadata, browser, MCP, tool, or connection
authority. Proven pre-dispatch failure is `no_effect`; known standardized
settlement records only sanitized facts. Once a token request may have left the
host, missing settlement takes the credential-mutation `outcome_unknown` path
and is never retried. Provider activation and adapter selection grant nothing.

An activated public-metadata adapter registers one exact inert descriptor. A
trusted connection setup command explicitly selects one compatible descriptor
from a Core-issued option snapshot and seals it into the connection
authorization binding; activation order, plugin preference, or sole
availability selects none. Zero, multiple, missing, or stale choices are a
closed non-ready reason, never a fallback. Its
currentness seal binds connection-type id and digest; adapter plugin id;
activated-manifest digest; runtime-artifact revision; facet, membrane, request,
and result digests; authorization-profile digest; host-membrane revision; and
the selected registration and registration-selection digests. Core revalidates
it before metadata admission,
authorization-URL publication, callback admission, exchange dispatch, refresh dispatch, and
credential commit. Pre-dispatch drift is no effect and recomputed
`temporarily_unavailable` or `drifted` readiness. When drift is discovered
after an exchange may have left the host, the coordinator quarantines the
response and candidate bundle and the authorization becomes `outcome_unknown`;
it never selects a fallback adapter or retries.

The facet's closed descriptor fields are `adapter_id`, adapter plugin id,
connection-type owner plugin id, connection-type id and declaration digest,
authorization-profile id and digest, membrane id and revision, request and
result schema digests, runtime-contribution id, and runtime-contribution digest.
There is no wildcard connection type. Same-plugin ownership is ordinary;
cross-plugin compatibility is only the exact inert connection-type coordinate
and grants neither connection nor secret access. The separately activated
`connection.authorization.oauth.public_metadata_runtime.v1` contribution
binds that descriptor to one pure callable and its runtime artifact. Facet and
runtime stage, publish, disable, and disappear atomically under the ordinary
plugin lifecycle; partial publication is unavailable.

One plugin may stage at most 128 such descriptors. Each runtime contribution
uses one plain synchronous Python function with exactly one mandatory positional
request argument; asynchronous/generator functions, callable objects, optional
arguments and extra arguments are outside this membrane. These registration
restrictions grant no operation context or execution authority.

The discovery-ceremony clarification on 2026-09-08 scopes this explicit adapter
choice to its authorization attempt. Connect offers a fresh compatible-adapter
snapshot and requires an explicit choice, including for a sole option. The
first approval's closed parent metadata retains the complete inert descriptor,
activated manifest/artifact coordinates and option/presenter commitments. It
is the durable evidence of that attempt's choice; there is no ambient default
or independent adapter pointer to follow. The chosen commitment is carried
unchanged into the second approval and successful authorization binding.
Changing it requires the existing full explicit reauthorization path.

A host-owned, prevalidated `OAuthClientRegistration` catalog is the sole source
of client identity. Each immutable record binds its registration id and digest,
stable registration-slot digest;
exact connection-type id and declaration digest; authorization profile;
one exact canonical issuer and exact protected-resource constraints; client id; public or
confidential client class; exact allowed callback URI; closed token-endpoint
client-auth method; default scope set; allowed scope ceiling; scope-derivation
policy; fixed `rfc8707_single_resource` audience mechanism; fixed
`rfc9207_required` issuer-response validation; exact required non-secret
protected-resource endpoint setting field;
optional host-vault client-secret requirement; and one closed origin
with source provenance. `plugin_declaration` origin commits the declaring
plugin id, release coordinate, activated-manifest digest, declaration id and
digest. `local_operator` origin commits the exact user-owned remote-source brane
id, positive revision, content digest, relation digest, and controlling command
operation. Impossible mixtures reject.

The validated record is an event-backed brane of type
`connection.authorization.oauth.client_registration.v1`. For
`local_operator` origin it is related to the exact custom remote-source brane by
`connection.authorization.oauth.client_registration.source.v1`; for
`plugin_declaration` origin the exact activated release and connection-type
coordinates above are its closed source provenance and no synthetic relation
target is invented. Canonical
source `kernel.connection_authorizations.oauth` owns only the
closed metadata events
`kernel.connection_authorization.oauth.client_registration.published` and
`.retired`. Publication consumes an expected source/catalog revision and is
idempotent only for the identical full commitment. The closed `published`
event carries the new full commitment, expected catalog-current coordinate, and
exact `supersedes_registration_id_and_digest | null`. The stable slot is
`(plugin_declaration, declaring_plugin_id, connection_type_id, declaration_id)`
for a plugin origin or `(local_operator, remote_source_brane_id)` for the sole
v1 operator registration of a custom source; release and source revision are
record provenance, not lineage keys. `supersedes` must be null exactly when the
slot has no current record and otherwise must equal that slot's exact expected
current id and digest. Applying that one canonical event both makes the new
record current in its slot and, when non-null, makes the exact predecessor
unavailable; therefore every event-stream prefix has at most one current record
per slot while registrations in different slots remain independently current.
The local append and rebuildable current-pointer update share one expected-
current transaction, and CAS loss appends no event. The separate `retired`
event is used only to retire the exact expected current id and digest in one
slot without a replacement; a null, cross-slot, or stale predecessor rejects. No
later retirement fact is required to make a superseded record non-current.
Replay derives currentness from each individual event and treats a projection
pointer as rebuildable acceleration, never canonical truth. Retirement and
source/plugin deactivation make a record unavailable but never erase history or
credential-custody joins. Mutable catalog and readiness tables rebuild only
from these events, relations, and current plugin/source facts after restart.
No event contains a client secret, token, authorization response, or remote
document.

A record may enter the catalog only from one of two trusted local ceremonies:
activation of an inert, digest-bound registration declaration from the exact
connection-owning plugin release, or an explicit local operator registration
for a user-owned remote source. In both cases Core validates and publishes the
record; the plugin or operator input does not become runtime authority by
declaration alone. Source revision, release, declaration, or any registration
field change creates a new coordinate and digest rather than mutating or
silently reviving an old record.

The inert source declaration is
`connection.authorization.oauth.client_registration_declaration.v1`, distinct
from the validated host catalog record. It binds declaring plugin and release,
exact connection-type id and connection-type-declaration digest, authorization
profile, one exact canonical issuer and protected-resource constraints, public client id and class, callback,
client-auth method, default and ceiling scope sets, derivation policy, the fixed
`rfc8707_single_resource` audience and `rfc9207_required` issuer-response
mechanisms, exact
protected-resource endpoint setting field, and optional named vault
requirement. Its own canonical declaration digest excludes the containing
activated-manifest digest, so neither preimage is self-referential. After the
manifest digest is independently computed and activation succeeds, Core derives
a separate activation-enriched provenance tuple containing plugin, release,
activated-manifest, declaration id and declaration digest; only that downstream
tuple enters the validated catalog record. Declaration replacement never
mutates an existing record or grants authorization.

Manifest placement is the optional top-level
`connection_authorization_declarations` array. It contains at most 64 inert JSON
objects, at most 16,384 canonical UTF-8 bytes each and 262,144 bytes together.
Absent and empty values have the same legacy manifest commitment; non-empty
values enter the manifest preimage outside `connection_types`. The kernel only
freezes bounded metadata. Application activation validates each closed OAuth
declaration, its unique declaration id, exact owning plugin, release version,
connection-type digest, standard profile and endpoint/secret requirements before
activation work. No executable contribution supplies these declarations.

After successful activation, one local writer rechecks the current source and
activation and publishes all declarations atomically. An identical current
record keeps its registration identity and slot revision. A changed declaration
creates a new immutable record; a retired empty slot is never silently revived.
A failed or uncertain publication confers no readiness; repeating the explicit
activation may complete a previously unpublished slot, without network, vault,
selection, or authorization effects. Runtime use independently revalidates the
exact callback listener, profile, consumer and current origin.

The endpoint field is accepted only when the same exact connection-type
declaration requires it as one bounded top-level non-secret string. For a
remote-MCP source it must equal that source declaration's
`endpoint_setting_field`; for a typed provider it must equal the endpoint field
named by its authorization profile. A plugin declaration, custom source, or
operator input cannot nominate a different setting, arbitrary URL, or secret
field after activation.

Neither a plugin source facet nor a custom remote-source brane carries a
validated registration coordinate or digest. It carries only the inert
registration requirement and, for the plugin origin, its same-release
declaration id and digest. A trusted setup operation selects one exact current
catalog record from a Core-issued compatible option snapshot and creates
`connection.authorization.oauth.client_registration_selection.v1`. That
binding commits `consumer_class`, its selected parent coordinates, selected
record id and digest, connection binding, authorization profile, presenter and
option-snapshot proof, nonce, and positive revision. It has two closed parent
variants. `remote_mcp`
requires exactly the normalized remote-source binding digest and omits typed-
provider fields. `typed_capability` instead requires the exact provider,
provider-plugin, activated-artifact, contract-package, typed contract-policy,
protected-resource-compatibility-facet, and authorization-profile digests and
omits the remote-source field. Impossible
mixtures reject. Sole availability, declaration order, or a stale prior
selection chooses nothing.

For Web setup, the host binds a bounded, two-minute registration option snapshot
to the exact connection, normalized consumer, authenticated local authority,
active root presenter session and exact Origin. An explicit selected option
consumes that held request before its canonical slot CAS; a failed or uncertain
CAS is not retried from the same request. A repeated HTTP submission after a
confirmed selection retrieves the retained next setup step without a new choice.
A missing or stale selection exposes this choice before metadata-adapter options.
A still-current selection may be reused after its independent parents are checked.
No registration is created by this interface, and selection grants neither
metadata lookup nor browser-launch consent.

The selection is a downstream join: its digest is sealed into authorization,
profile, scopes, and operation plans, but is never fed back into a remote
source, typed-provider contribution, or registration preimage. A local-operator
registration may commit its source revision as provenance and a plugin
registration may commit its activated release; neither source commits the
derived catalog record. Core therefore publishes the chosen consumer parent,
then registration, then selection in a finite order and revalidates both
independent parents before every use. Consumer, record, or selection drift
makes authorization non-ready without substitution.

The v1 client-auth values are `none`, `client_secret_basic`, and
`client_secret_post`; public clients require `none`, and confidential clients
require exactly one of the latter two plus the named vault requirement. The
default scope set must be a subset of the immutable allowed ceiling. Only the
host's fixed `default` derivation policy may select it; v1 has no runtime scope-
step-up policy and accepts no remote free-form scopes. Unknown methods,
multiple methods, an empty confidential requirement, or a scope outside the
ceiling makes the registration unavailable.

The local-operator registration ceremony is restricted to the controlling-
terminal CLI or an equivalently accepted future admin presenter; ordinary
Shell and HTTP routes cannot publish caller-supplied registrations. The
2026-09-11 reviewed public-client onboarding extension below is the sole
exception for host-validated RFC 7591 results. It accepts only
the bounded public registration fields and a named host-vault requirement,
never a secret value, token, arbitrary callback, remote registration document,
or dynamic discovery result. Secret entry remains the separate trusted
connection/vault ceremony.

Remote metadata, an adapter, a connection instance, the Shell, or a model
cannot create, replace, or widen a registration. A plugin declaration may name
a public client id and a host-vault secret requirement but never embeds a
secret value. Only the host coordinator resolves that exact requirement while
constructing the registration-bound client-auth method. No plugin adapter
receives the secret value or reference, a registration selector, or a vault.

Unreviewed Dynamic Client Registration is not admitted. A custom OAuth server
is honestly non-ready when no prevalidated registration matches its validated
issuer, resource, profile, and callback. Discovery success, a client id offered
by a server, or an OAuth-looking endpoint never makes that connection ready;
inspection reports the closed `client_registration_required` reason without
inventing a fallback registration.

### Issuer Discovery Is Complete And Deterministic

Every v1 registration record constrains one exact canonical issuer before any
remote metadata is read. The mandatory protected-resource metadata adapter must
return the complete bounded `authorization_servers` member and source-document
digest; it cannot discard, reorder, rank, or select an entry. Core validates
the raw member, rejects literal duplicate issuer identities, sorts the complete
exact string set for hashing, and creates
`connection.authorization.oauth.authorization_server_candidates.v1`. That
value commits the configured canonical resource; deterministic protected-
resource metadata candidate URIs and their complete success/absence evidence;
the one admitted source URI and metadata digest; the complete candidate set;
profile, adapter-currentness, registration-selection and selected-record
digests; network-policy revision; and its own positive observation revision.
V1 requires one unambiguous current protected-resource metadata document and a
non-empty candidate set. First-response order, adapter preference, and remote
list order select nothing.

Core intersects that complete set with the selected registration's exact
issuer and the profile, resource, and public-network constraints. The result
must be exactly that one issuer. Missing `authorization_servers`, zero matches,
duplicate or malformed entries, more than one compatible normalized identity,
multiple successful documents, conflicting documents, or stale evidence makes
the authorization non-ready with a closed reason; Core does not fall back to a
registration hint or ask an adapter to choose. It then reads authorization-
server metadata from the bounded RFC 8414/OIDC candidate sequence derived from
that issuer. The returned metadata must contain an `issuer` that equals the
registration issuer under RFC 3986 simple-string comparison. The authenticated
`authorization_response_iss_parameter_supported` value controls whether a missing
callback `iss` is rejected; any present `iss` must match literally. Zero, multiple,
redirected, stale, or conflicting authorization-server documents fail closed.

The standard-server clarification on 2026-09-08 fixes compatibility with the
existing profile: metadata must advertise response type `code`, PKCE method
`S256`, and the selected registration's token-endpoint authentication method.
If the authentication-method member is absent, RFC 8414's sole default is
`client_secret_basic`; absence cannot prove public-client or POST-secret
support. Grant types must include `authorization_code`; an absent grant-types
member has RFC 8414's default `authorization_code` and `implicit`. Missing PKCE
metadata supplies no PKCE support. No fallback method or downgrade is admitted.
These rules follow [RFC 8414 section 2](https://www.rfc-editor.org/rfc/rfc8414.html#section-2)
and the existing fixed S256 profile.

The resource may omit its bearer-method advertisement. An explicit list that
excludes `header` is incompatible with the fixed Bearer-header transport.
The fresh browser review combines the operator's registration defaults with the
current resource challenge's scopes, or resource `scopes_supported` when no scope
challenge is present. Advertised supported scopes are not a ceiling on a challenge.
Previously granted scopes from the same issuer and resource are retained during
reauthorization. `offline_access` is added only with refresh opt-in and explicit
server support. New reviews retain their exact protected-resource metadata record
and previously granted scope set alongside the requested scopes. No metadata read
grants these permissions: the user must approve the new browser review.

The 2026-09-29 scope-choice amendment gives an explicitly empty registration
choice precedence when no previously granted scopes exist: the request remains
unnamed, including with advertised scopes and refresh opt-in. The provider's
consent page chooses permissions; the returned set binds the new generation.
Fresh review parents include `scope_request_policy=registration_choice_v1`
alongside the resource record and previous grants. Historical parents without
that field retain their recorded derivation (discovery requirements when those
two evidence fields exist, otherwise registration defaults). The discriminator
is covered by the approval digest and current-review equality; historical decoding
does not grant new consent. Named defaults and nonempty previous grants retain
the union rule above, and refresh retains exact equality. The trusted client
configuration explicitly distinguishes choosing permissions at sign-in from
requesting named scopes. Authorization inspection may expose only the closed
quarantine diagnostic for the latest operation, never token or candidate material;
`scope_changed` explains that a new permission review is needed.
Compatibility validates the full normalized documents and exact registration;
it supplies no browser consent, credential use or refresh grant.

Only Core creates
`connection.authorization.oauth.issuer_selection.v1`. Its closed proof binds
the canonical resource and exact issuer; candidate-set and protected-resource-
metadata digests; authorization-server metadata URI and digest; profile,
registration-selection, selected-record, adapter-currentness and network-
policy digests; RFC 8707 and RFC 9207 mechanism ids; positive revision; and
expiry. It is deterministic validation evidence, not presenter consent,
authority, or a provider selector. The issuer, candidate set, both source-
metadata digests, and selection-proof digest are sealed into the network
binding, browser/code-exchange/refresh scopes and request commitments, pending
attempt and callback admission, candidate-validation fact, authorization
generation and binding, and every downstream credential-use context. Drift in
any parent invalidates readiness before dispatch. The acyclic order is selected
registration first, protected-resource observation and complete candidate set
next, authorization-server observation and issuer-selection proof next, and
network/authorization bindings last; no remote observation or selection digest
enters a registration preimage.

The proof-lifetime amendment on 2026-09-08 assigns the previously unspecified
expiry consumer. The proof's admission window lasts at most 120 seconds from
host validation and cannot exceed its original operation deadline. A prepared
or approved second review cannot be consumed after that cutoff; rebuilding or
reprinting the same proof cannot extend it. The live host also retains the
original monotonic cutoff, so wall-clock rollback cannot renew the window.
The proof is not consent: consumption still requires the exact trusted second
decision and every current parent join.

After that approval is consumed, its exact proof is historical evidence for
the already admitted bounded ceremony, callback and credential publication.
Those operations use their own narrower pending/effect deadlines and original
parent fences. A published generation retains this immutable lineage for
same-scope refresh and credential use; the proof's spent admission timestamp
does not itself expire an established authorization. No proof field may be
updated in place to manufacture freshness. Actual parent drift or a new
issuer-proof record requires the existing new-generation rules. This resolves
the old undelimited expiry wording consistently with durable consent and
unchanged-generation maintenance; it adds no metadata revalidation request,
automatic retry, approval renewal or authority from historical decoding.

### Host-Owned Browser Ceremony

Only an explicit trusted local command starts authorization or
reauthorization. The application coordinator, not a provider plugin or Shell,
owns command idempotency, one-use state, PKCE S256, attempt expiry, exact
redirect binding, callback admission, issuer and resource validation, secret
custody, durable transitions, and redaction.

Before state creation the trusted presenter shows the exact connection,
resource, uniquely validated issuer and registration, protected-resource and
authorization-server metadata evidence, requested default scopes, external
browser navigation, code-exchange effect, and whether same-scope background
refresh maintenance will be granted. It also states that this exact resource
receives the bearer, that its authorized responses may reach typed callers,
Shell catalog presentation, or the selected model, and that exact/wrapper
reflection rejection cannot detect an arbitrary transform. The resulting
approved `connection.authorization.oauth.ceremony_approval.v1` record binds
all of those fields, the complete candidate-set and issuer-selection-proof
digests, the option snapshot, nonce, and expiry. Core derives the one-shot
scopes and, only after proven exchange, the durable maintenance grant from the
atomically consumed approved revision of that record. The Web presenter proof
only authenticates the decision that changes the prepared record; it is not
reusable effect authority. A raw Boolean, callback, plugin UI, or browser
success cannot approve or widen either record or scope.

Core first derives one canonical RFC 8707 resource-indicator commitment solely
from the already independent authorization-profile id and digest, fixed
`rfc8707_single_resource` mechanism, client-registration-selection and selected-
record digests, and canonical protected-resource URI and digest. It contains no
endpoint projection, resource-endpoint binding, authorization binding,
credential, or descendant digest. The fixed first-party encoder must place exactly one
`resource` parameter with those exact canonical bytes in the authorization
request, authorization-code token request, and every refresh-token request.
The profile, registration selection, and selected record commit only the fixed
mechanism and input resource constraints as ancestors; they do not contain the
resulting digest. The downstream consumed ceremony-approval record and Web
presenter-proof digests, authorization parameters,
all three request commitments, browser/code-exchange/refresh scopes and seals,
candidate-validation fact, authorization generation and binding, credential
revision, protected-resource context, and access-token-release seal commit that
resource-indicator digest. Missing, duplicate, reordered-as-multiple, or
mismatched values fail before dispatch; an authorization server or adapter that
does not support this exact single-resource flow is non-ready. Scope text,
issuer identity, an endpoint match, or a token's opaque shape never substitutes
for that audience request.

The application coordinator owns state and PKCE generation, browser callback
admission, operation/lease orchestration, authority and currentness checks,
credential custody, typed-result validation, and durable settlement. The fixed
first-party providers own standard OAuth URL/form construction and response
parsing; every actual network or browser effect crosses only the sealed host
transport membrane above. Neither side may perform the other's responsibility.
The mandatory selected public-metadata adapter is a pure, deterministic
normalizer behind that membrane. It receives only immutable,
bounded, secretless public discovery fields and the sealed public provider type
and returns only one closed normalization result. It receives no state, code,
verifier, client secret, token or token response, credential reference, vault
handle, authorization header, arbitrary header or body, callback, network
handle, mutable object, event writer, or settlement authority. It cannot invent
an endpoint absent from the host-validated input, and Core validates its result
again. A provider requiring secret-aware or nonstandard request shaping is
unsupported in v1 rather than widening this membrane. OAuth vocabulary remains
outside the kernel.

The host-owned standard OAuth profile contributes one exact no-quirks adapter
through the same facet; it is never an implicit fallback. Provider-specific
normalizers are selected and current under the identical rules.

### Bearer Audience And Destination Are One Sealed Join

Authorization for one protected resource cannot release a bearer to an
independently configured destination. From the exact connection revision and
the registration's prevalidated endpoint field, Core constructs one immutable
`connection.authorization.oauth.endpoint_projection.v1` containing the
connection-type and declaration digests, endpoint-field projection digest,
canonical absolute HTTPS endpoint, and endpoint digest. For remote MCP it must
equal ADR-159's independently derived remote-endpoint projection; for a typed
provider it must equal the endpoint projection sealed by that provider's
authorization profile. A mismatch is non-ready before credential access.

Core then derives
`connection.authorization.oauth.resource_endpoint_binding.v1` with exactly the
authorization id and generation, connection binding digest, client-
registration-selection and selected-record digests, authorization-profile and
protected-resource digests, the fixed audience-mechanism and resource-indicator
digest, destination projection and endpoint digests, fixed match-policy id,
canonical origin digest, resource-path digest, endpoint-path digest, and
resulting binding digest. Both the
canonical protected resource and endpoint must be absolute HTTPS values with no
userinfo, query, or fragment. Scheme, normalized host, and effective port must
match exactly. The endpoint path must equal the resource path or be its
descendant at a slash-delimited segment boundary; root resource path `/` admits
only paths on that same exact origin. Percent-encoding, IDNA, default-port, path,
and Unicode canonicalization are fixed by the frozen limits and endpoint rules below. There
is no suffix match, substring match, redirect inheritance, wildcard host,
alternate origin, or provider-declared exception.

The acyclic construction order is source/declaration and connection first;
validated registration record next; registration selection from its consumer
and record parents; then the resource-indicator commitment and endpoint
projection from their already complete parents; then the resource-endpoint
binding from the indicator, selection, record, connection, profile, resource,
and endpoint projection; then the protected-resource observation, complete
authorization-server candidate set, authorization-server observation, and
issuer-selection proof in that order; and finally the network and authorization
bindings. No descendant digest enters an ancestor preimage. The authorization binding, together with the
saved profile, Agent-tool scope, MCP catalog/invoke scopes, and one-use token-
release and dispatch seals, commits the resource-endpoint binding digest. Core
revalidates every parent projection and the match
immediately before `require_access_token()` or
`require_oauth_access_token()`, and again immediately before protected-resource
dispatch. Drift invalidates the accessor before bytes leave. A token is never
released merely because its authorization and a destination are each current
in isolation.

OAuth-backed protected-resource use has two exact token-release membranes. A
typed capability provider whose plugin owns the bound connection type may
receive `connection.authorization.oauth.protected_resource_context.v1` only
after its ordinary capability, Agent-use when applicable, connection,
authorization, grant, and one-use invocation admission all pass. The context
seals provider/plugin/artifact/package, the exact protected-resource-
compatibility-facet digest, connection and authorization bindings,
resource-indicator and resource-endpoint bindings, resource and issuer,
credential revision, `oauth_protected_resource_strict.v1`, bearer-response-
guard and recipient-confidentiality-acceptance digests, operation id,
deadline, and a
one-use `connection.authorization.oauth.access_token_release.operation_seal.v1`.
V1 admits one bearer-bearing protected-resource request per typed capability
invocation. Its read-only `endpoint_projection` property returns the exact
selected `OAuthEndpointProjection`, without a connection selector. The fixed
context protocol commits `endpoint_property=endpoint_projection` and
`endpoint_value=exact_selected_oauth_endpoint_projection`.
Before its no-argument `require_access_token()` can release the
current access token, the typed provider must consume the context's one-use
`mark_protected_resource_dispatch_started(canonical_target,
request_commitment_digest)` fence. Core validates the target and policy below,
durably commits only its digest and dispatch classification, and immediately
revalidates every authority and binding. The marker returns only an opaque,
operation-affine approved-address binding that the provider transport must
consume for that request; it is neither a destination selector nor reusable
network authority. The access-token-release seal is usable only after it also
commits the compatibility-facet digest, canonical-target digest, request-
commitment digest, approved-address binding digest, protected-resource-policy
revision, bearer-response-guard revision, recipient-confidentiality-acceptance
digest, and consumed dispatch-fence revision. The accessor exposes no refresh token,
code, verifier, client secret, credential reference, vault, selector, or refresh
operation. After the same request returns and before parsing or release, the
typed provider must call the context's one-use
`admit_protected_response(bounded_response_bytes)`. The host guard scans those
exact raw bytes and returns only an opaque operation-affine raw-response handle.
After the provider returns its ordinary closed capability response, Core scans
its canonical normalized bytes while the credential-use fence still holds and
joins that digest with the raw handle into the final host-only response-
admission digest. Missing, duplicate, mismatched, or blocked admission rejects
the response; the digest is operation state, not an ADR-117 request or response
field. No caller, surface, catalog, Agent custody, or model release occurs
before it exists. ADR-159's
`agent.tool.remote_connection_context.v1` is the separate cross-plugin membrane
for its selected gateway and applies the same single-token restriction. In
both cases trusted plugin code necessarily receives the ephemeral bearer value;
this is an explicit TCB disclosure, not a claim that the process prevents
copying. The contract and policy require use only as the Bearer header to the
sealed resource and no serialization, persistence, logging, tracing, event,
or Branespace/plugin-authored result or model release. A selected resource can
reflect or transform a credential in its response; ADR-159 therefore makes the
credential recipient an explicit non-reflection confidentiality TCB for any
result-disclosure lane, requires trusted presentation of that limitation, and
uses exact-token and fixed-wrapper rejection only as defense in depth. This
boundary makes no confidentiality claim against an arbitrarily transforming
recipient. At settlement or uncertainty the host invalidates the
accessor, context, and one-use release seal. It cannot revoke a bearer value
already copied by trusted plugin code; that value remains technically usable
until its provider expiry or provider-side revocation. Plugin trust, bounded
lifetime, least privilege, and audit are the implemented controls, not process
containment or magical token erasure.

`connection.bearer_response_guard.v1`, stewarded by
`ai.branespace.core.connections`, is the protocol-neutral universal host
release policy for every bearer-authenticated protected-resource response
admitted by this OAuth lifecycle or ADR-159's static-bearer Agent-tool path:
an OAuth-context-backed direct typed capability, an OAuth-context-backed typed
Agent tool, and a static- or OAuth-bearer remote-MCP catalog read or invoke.
It does not classify arbitrary named ADR-074 secret requirements, widen the
legacy `ProviderInvocationContext`, or claim coverage for an unchanged direct
typed static-secret provider call; ADR-159 makes that class ineligible for its
new function-tool profiles until a future exact typed static-Bearer membrane is
accepted. Before
bounded response bytes or any normalized derivative may enter a
durable catalog/result projection, log, trace, activity, receipt, Shell or CLI
presentation, ordinary caller result, Agent result custody, model definition,
or model result frame, the exact operation must obtain a host-created response-
admission digest. Core checks the bounded raw and normalized text/canonical
bytes against the operation-affine bearer and the finite reversible wrapper
encodings fixed by the frozen limits and endpoint rules below. The protected-resource
context or remote-connection context retains the bearer only long enough to
perform that comparison; the provider/gateway cannot mint the digest, and a
returned result without its matching digest is invalid.

An exact or fixed-wrapper match makes the payload unreachable and records only
the closed `credential_reflection_blocked` diagnostic in the already governed
catalog-operation or capability settlement/receipt fact; it creates no new
event family and releases no response. That committed fact also atomically
invalidates the exact recipient-confidentiality-acceptance revision and makes
every catalog, authorization/resource, typed-provider, Agent-tool, and direct-
caller readiness join that depends on it non-ready before any later bearer
release. The rule applies whether the hit came from catalog read or dispatched
invocation; the same credential, source, provider, or authorization generation
cannot simply try again. It neither fabricates provider revocation nor changes
OAuth lifecycle truth. A later path requires an explicit trusted-host repair
that revalidates the recipient, source/provider and current credential binding,
creates a fresh recipient-acceptance revision under the governed presenter and
policy path, and rebinds/regrants every stale dependent scope; an automatic
refresh, retry, readiness poll, or unchanged acceptance cannot clear the
fence. For a dispatched capability, the external effect classification still
follows independent settlement evidence; the guard never proves no effect or
permits retry. For an OAuth-backed path, the explicit repair above is the full
two-stage reauthorization ceremony and therefore creates a new authorization
generation; there is no unlisted repair route or command. For a static-Bearer
MCP path, the repair is ADR-159's fresh trusted catalog/profile recipient
acceptance. This scan is defense in depth, not a proof against
arbitrary transforms, encryption, or semantic encoding. The selected resource
is therefore an explicit confidentiality TCB for non-reflection even though all
of its response content remains semantically untrusted. The ceremony records
the trusted presenter's acceptance of that exact recipient and limitation, and
host policy must also allow it. If either treats the recipient as hostile, no
bearer-backed response-release path is eligible unless an exact typed contract
provides a separately reviewed sanitizer and authority boundary; arbitrary MCP
has no such sanitizer in v1. Trusted provider/gateway code is independently in
the TCB because it receives the bearer and response bytes; this policy is not
process containment.

`oauth_protected_resource_strict.v1` applies to every typed-provider request
that carries the released bearer. Eligibility requires one provider-owned inert
`connection.authorization.oauth.protected_resource_compatibility.v1` facet
staged atomically with the exact provider, package, and runtime artifact. Its
closed fields bind compatibility id; provider and capability; contract steward,
contract/package ids and digests; owning connection type and declaration;
authorization profile; exact endpoint setting field; protected-resource-context
protocol digest; and `oauth_protected_resource_strict.v1` policy digest. Core
derives the provider plugin, activated-manifest digest, and runtime-artifact
revision during registration. The facet has no callable, token accessor,
connection selector, or authority; source presentation and sole availability
cannot create or select it. Missing, duplicate, stale, or mismatched
compatibility makes the typed OAuth path non-ready without affecting the same
capability's separately authorized non-OAuth use. For an Agent-tool path,
ADR-159's Agent-use scope and one-use invocation seal commit this facet digest,
the policy digest, and the resource-indicator digest as orthogonal OAuth joins;
they do not add the policy to `agent.tool.policy.v1.network_policy_class` or
substitute for the typed leaf grant. The canonical target must be absolute HTTPS,
have no user information or fragment, match the exact normalized scheme, host,
and effective port of the endpoint projection, and remain at the sealed path or
a slash-segment descendant; query data cannot change that destination and must
never contain the bearer. Immediately before token release Core resolves and
rechecks every A and AAAA answer, rejects IP literals and loopback, private,
link-local, carrier-grade NAT, multicast, unspecified, documentation,
benchmark, reserved, and metadata-service ranges, and issues only the exact
operation-affine address binding. The trusted provider transport must consume
that binding while preserving TLS hostname verification, use no ambient proxy
or DNS fallback, follow no redirect, fail every 3xx response, and never forward
the Authorization header to another target. A provider/runtime artifact that
does not bind and conform to this policy is ineligible for the OAuth profile.
The dispatch marker is conservative: after it is consumed, a crash is possibly
effectful even if socket transmission cannot be proved. The final marker CAS
and a refresh current-pointer CAS are serialized. If refresh wins, the stale
context fails before token release or dispatch. If the marker wins, it creates
an exact operation/credential-revision use fence held through token release and
that request's known settlement or, for an OAuth MCP tool, the separately proved
host-custody closure specified below; refresh cannot advance the pointer until
the fence is released.
Crash or uncertain tool settlement without that proof preserves the fence until
the explicit uncertainty/reconciliation path resolves or supersedes it; timeout
does not guess release. Plugins remain trusted
same-user code with `containment=none`; these contract, currentness, and
conformance controls are not represented as an OS sandbox or revocation of a
copied bearer.

The typed compatibility declaration is a closed metadata object with
`schema_id`, `schema_version`, `compatibility_id`, `provider_id`,
`capability_name`, `contract_steward_plugin_id`, `contract_id`,
`contract_digest`, `connection_type_id`, `connection_type_declaration_digest`,
`authorization_profile_id`, `authorization_profile_digest`,
`endpoint_setting_field`, `client_registration_declaration_id`,
`client_registration_declaration_digest`, `context_protocol_digest`, and
`network_policy_digest`. The inert same-release registration requirement is
independent of its downstream catalog record. Core seals the declaration digest,
provider plugin, activated manifest and runtime artifact into the activated
compatibility digest; no activation coordinate feeds its own preimage.
Runtime publication checks the exact owning connection type, registration
declaration, provided contract package and context-taking handler atomically.
At most 64 declarations are staged per release, without duplicate compatibility
ids or provider/capability/connection-type tuples. Publication performs no I/O,
chooses no connection, and grants no authorization.

The standard typed transport consumes the opaque approved address through
`send_protected_resource_request(address, method, target, headers, body)`. It
recomputes the request commitment before address consumption, pins the complete
public DNS answer set and verifies the original TLS hostname, then calls the
operation's no-argument accessor. Only the generated Authorization header
carries the bearer. No proxy, secondary destination, redirect, or retry is
available. The provider receives only integer HTTP status and bounded body;
it must still call `admit_protected_response` before parsing the body. Transport
return alone is neither response admission nor known capability settlement.

The request commitment is H(`connection.authorization.oauth.protected_resource_request.v1`,
`{method, target_digest, headers_digest, body_digest, body_bytes}`). Target digest
uses H(`connection.authorization.oauth.protected_resource_target.v1`, `{target}`).
Headers digest uses H(`connection.authorization.oauth.protected_resource_headers.v1`,
the sorted array of `[lowercase_name, value]` pairs). Body digest is SHA-256 of
the exact bytes. Supported uppercase methods are GET, HEAD, POST, PUT, PATCH,
DELETE and OPTIONS; GET and HEAD carry no body. Body size is at most 1,048,576
bytes. At most 32 additional fields contribute at most 4,096 serialized header
bytes, within the 16,384-byte complete header limit. Authorization, proxy
authorization, Host, connection/framing, compression negotiation, upgrade,
expectation, trailer and Cookie fields are transport-owned or prohibited.
No header value contains a control character. The optional nonempty query is
ASCII URI data with canonical uppercase percent escapes, no encoded controls,
backslash or nested escape, and no bearer or fixed-wrapper encoding of it.

An approved-address binding digest is
H(`connection.authorization.oauth.approved_resource_address.v1`,
`{operation_id, request_commitment_digest, target_digest, host, port, addresses,
network_policy_digest}`), with the sorted unique public numeric address array.
Only its digest enters the invocation commitment. It is an ephemeral,
nonserializable object bound to one host thread, request and deadline. Successful
consumption or any failed attempt makes a second send unavailable.

These two contexts deliberately resolve the exact connection id already sealed
into the typed provider or remote-source/profile binding. They do not use or
change ADR-074's global default-by-type selector. This is the only admitted
exact-instance exception, and the MCP variant is the only cross-plugin
connection-use exception: Core revalidates the owning connection declaration,
exact instance revision, normalized endpoint projection, authorization
generation, resource-endpoint binding, selected consumer/provider, scopes,
grants, and one-operation seal
before release. No generic `ProviderInvocationContext`, default resolver, other
plugin, or caller-selected connection gains exact-instance or cross-plugin
access. ADR-074 names both narrow exceptions in its reciprocal amendment.

Before redirect, the host validates and binds the canonical protected resource,
expected issuer, current client-registration selection and selected record,
protected-resource metadata, complete authorization-server candidate set,
authorization-server metadata and issuer-selection proof, resource-endpoint
binding, exact callback URI, least-privilege scope set, state digest, PKCE
challenge, and expiry. The
raw one-use state and PKCE verifier are stored together in a fresh private vault
bundle whose reference is visible only to the pending-operation projection.
The pending operation and bundle are committed before the authorization URL is
released, so callback verification survives Core and browser restart. Neither
raw value enters an event or public projection. The PKCE verifier never enters
a browser-managed value. Raw state necessarily appears in the authorization
and callback URLs and may be retained by the external browser or provider;
Branespace makes no claim about those systems. Branespace does not copy it into
managed cookies, Web Storage, telemetry, access/application logs, or durable
navigation records.
Expiry or terminal consumption makes the pending bundle ineligible and queues
it for bounded cleanup. The short-lived authorization URL is launch material:
surfaces may open or present it only for the initiating user gesture and must
use `noopener` and `noreferrer`; they must not log, persist, telemetry-capture,
or place it in durable navigation history owned by Branespace.

The provider callback is an additional narrowly authenticated local HTTP
exception to the ordinary Shell bearer; ADR-042's existing handoff and
reattachment exceptions remain unchanged. Core uses the bounded state only to
locate, without consuming, the exact unexpired pending attempt. Every success
and error callback must then contain exactly one RFC 9207 `iss` value; metadata
must have advertised `authorization_response_iss_parameter_supported=true`,
and the decoded value must match the attempt's unique expected issuer by RFC
3986 simple string comparison. Missing, duplicate, malformed, unsupported, or
mismatched issuer values reject before state, code, or error consumption. Only
after that check and the exact callback binding pass does Core CAS-consume the
one-use state and, on success, consume the code once. It then returns a fixed
no-store local completion page. Access logging excludes the complete callback
query. State, code, issuer value, provider error descriptions, and callback URLs
are never echoed. Replay, expiry, mix-up, issuer, resource, redirect, or PKCE
mismatch fails before credential publication. The response sets no-store and no-referrer policies
and replaces the query-bearing callback history entry with a fixed local
completion path where the user agent permits it.

Every admitted endpoint is sealed into one
`connection.authorization.oauth.network_binding.v1`. It commits the canonical
resource URI, deterministic protected-resource metadata URI and exact source-
document digest, complete authorization-server-candidate-set digest, issuer and
issuer-selection-proof digest, authorization-server metadata URI and exact
document digest, authorization endpoint, token endpoint,
exact loopback callback, endpoint roles, HTTPS origins/hosts/ports/paths,
the exact single-resource indicator and RFC 9207 issuer-response commitments,
`oauth_public_strict.v1` policy revision, redirect policy, TLS policy,
data-egress class, adapter seal, registration-selection and selected-record
digests, and resource-endpoint-binding digest. Discovery may reach
only deterministic well-known candidates derived from the configured resource
or prevalidated issuer; remote metadata cannot supply a different origin.

`oauth_public_strict.v1` applies independently to every host-originated
metadata and token request. URLs reject user information, fragments, IP
literals, non-HTTPS schemes, and destinations resolving to loopback, private,
link-local, carrier-grade NAT, multicast, unspecified, documentation,
benchmark, reserved, or metadata-service ranges. The transport resolves and
rechecks every A and AAAA answer for each new connection, fails closed on mixed,
changed, empty, or unverifiable answers, binds an approved address while
preserving TLS hostname verification, uses no ambient proxy or DNS fallback,
and follows no HTTP redirect. Any 3xx response fails that request. Endpoint
syntax, public-destination policy, TLS identity, binding currentness, deadline,
and bounded response size are revalidated before every request.

The public-metadata transport clarification on 2026-09-08 fixes its bounded
HTTP/1.0 or HTTP/1.1 GET subset. Dispatch acknowledgement precedes even DNS.
The complete public address set is checked before connect and again before
document release; one numeric address is used, with no fallback or retry.
TLS retains native certificate/hostname validation, a TLS 1.2 minimum and
HTTP/1.1 ALPN, and does not enable ambient TLS key logging. The request contains
only the sealed path, Host, JSON Accept, identity Accept-Encoding and Connection
close. It sends no cookie, credential or ambient proxy configuration.

The metadata reader accepts a bounded 200 JSON body or known 404 absence; the
latter discards any bounded diagnostic body before the private result membrane.
Other statuses reject without retry. Duplicate/folded headers, compression,
ambiguous Content-Length/Transfer-Encoding, malformed framing, chunk extensions
and trailers reject. JSON is UTF-8; a charset parameter, when present, must
name UTF-8. Content-Length, chunked and close-delimited bodies each retain the
128 KiB document bound. Chunk framing has its own 16 KiB aggregate bound and
128-byte size-line bound. These are transport compatibility limits, not claims
that the rejected wire forms are all forbidden by HTTP. This reader supplies
neither discovery approval nor permission to select a candidate.

The 2026-11-30 amendment extends the 2026-09-28 response-cookie rule to every
unconsumed response header in every Core OAuth HTTP reader, including public
metadata, resource probes, client setup, token exchange, refresh and protected
resource reads. Validate the complete bounded header block, field names and
ASCII values and reject folded lines before discarding a field. Retain only
`Content-Type`, `Content-Length`, `Transfer-Encoding`, `Content-Encoding`
and `WWW-Authenticate`. Reject duplicates of the first four names, ignoring
case. Combine repeated `WWW-Authenticate` values in arrival order for the
existing challenge parser. Fields such as `Vary` and `Set-Cookie` are
discarded even when repeated. No cookie jar or request cookie is introduced.
The pinned `header_rules` values and policy digests continue to govern the
admitted fields. MCP Gateway independently applies the same syntax and framing
limits to its data plane and scans the complete raw response for credential
reflection, including bytes for discarded headers.

User-agent navigation is separate: the trusted presenter may launch only the
exact sealed authorization endpoint and public parameter commitment under the
one-shot launch scope. The external provider's browser UI may navigate, but no
client secret or token enters the URL, and Branespace accepts completion only
at the exact sealed loopback callback with one-use state and PKCE validation.
Browser navigation never creates an exception for host metadata or token
redirects.

The protected-resource URI is an audience and binding input, not authority to
perform a data-plane request. `oauth_protected_resource_strict.v1` owns the
typed-provider bearer data plane, while ADR-159's distinct `remote_mcp_strict`
policy owns the MCP data plane. `oauth_public_strict.v1` owns only host OAuth
metadata and token control-plane effects. None satisfies, widens, or relaxes
another, and OAuth discovery cannot smuggle an otherwise forbidden destination
into a typed or MCP tool binding.

### One Atomic Credential Bundle Per Revision

Access token, optional refresh token, token type, exact scopes, the exact
single-resource-indicator digest, and bounded expiry metadata are validated and
stored as one closed vault credential bundle
at a fresh immutable private bundle coordinate. Plugins and surfaces never
receive that coordinate. An access token is transmitted only as the exact
registration/profile-approved Bearer authorization header to the sealed
protected resource. The authorization code and PKCE verifier appear only in the
bounded authorization-code token request body; the refresh token appears only
in the bounded refresh request body to the sealed token endpoint. A client
secret is applied only by the registration's exact closed token-endpoint
client-auth method. None is sent to metadata endpoints or placed in a query,
redirect, prompt, tool argument, activity item, event, receipt, diagnostic, or
CLI argument.

Both pending state/PKCE material and credential revisions use ADR-074's writable
`os` vault adapter through new host-private bundle identities of the form
`os:_oauth.<connection_id>.<authorization_id>.<generation>.<kind>.<revision>`,
where `kind` is `pending` or `credential`. They have no plaintext, `env`, or
`dotenv` fallback and are not connection requirement `SecretRef` values. The
coordinate is private operation state, never a public setting, projection,
event field, or diagnostic. Ordinary `kernel.secret.*` metadata events do not
publish these internal coordinates; the sanitized authorization fact records
only bundle and operation digests. The vault adapter returns exact write,
presence, and deletion evidence to the coordinator, and only that evidence may
advance publication, reconciliation, or proven disconnect. This is a narrow
bounded amendment to ADR-074, not a generic private-secret namespace.

One durable private per-authorization custody inventory covers every generation
and every `pending`, reserved candidate, written candidate, current,
superseded-but-unretired, quarantined, deletion-pending, and proven-deleted
bundle coordinate. Reservation enters the inventory before any vault write;
successful deletion changes an entry only after exact vault proof, and failed
or uncertain cleanup retains it. The inventory is rebuilt from the canonical
metadata-only operation facts and deterministic coordinate components without
publishing the materialized coordinate. No timeout, generation replacement,
best-effort cleanup, or missing current pointer removes an entry by assumption.

Publishing a new credential revision follows one ordered protocol:

1. durably reserve the exact operation, expected authorization and credential
   revisions, and deterministic private candidate-bundle coordinate;
2. perform the bounded external exchange;
3. validate and store one complete new bundle at a fresh vault reference;
4. append the exact publication-eligible validation fact defined below;
5. atomically append the sanitized binding-publication fact and CAS the private
   current-bundle pointer; and
6. attempt to retire the prior bundle only after the new pointer commits,
   retaining it as `superseded_unretired` in the inventory until deletion is
   proven.

Before the exchange is dispatched, failure or CAS loss may abandon the attempt
and leave the prior proven revision current. Only a proven refresh operation in
the same authorization generation with unchanged connection, profile,
resource, issuer, client-registration selection and selected record, adapter,
protected-resource metadata, complete authorization-server candidate set,
authorization-server metadata, issuer-selection proof, network, resource-
endpoint, principal, and granted-scope bindings may retain its
prior refresh token when the successful response omits a replacement. Authorization-code
exchange and reauthorization never inherit a predecessor generation's refresh
token: omission creates an access-token-only bundle when the exact profile
permits one, otherwise it settles `action_required`. Access and refresh values
are never updated independently.

Once the external exchange may have occurred, CAS loss, local commit
uncertainty, or a crash between token response and pointer publication makes
the authorization `outcome_unknown`, never `action_required`. The candidate
bundle is quarantined and preserved. The prior and candidate bundles are both
ineligible for ordinary invocation and neither is deleted, overwritten, or
selected by freshness guesses. They remain in private custody until the exact
reconciliation below succeeds, a later explicit reauthorization supersedes
them, or a proven explicit local disconnect retires all custody. No database
transaction is falsely claimed to be atomic with an external token service or
vault.

Before a response-valid candidate can become publication-eligible, the
coordinator appends one metadata-only
`connection.authorization.oauth.credential_candidate.validation.v1` fact for
code exchange, or the same-generation
`connection.authorization.oauth.refresh_candidate.validation.v1` variant. Its
commitment binds the exact attempt and candidate-bundle digest; authorization
and credential revisions; effective canonical scope set; connection,
registration-selection and selected-record, authorization-profile, adapter,
protected-resource metadata, complete authorization-server candidate set,
authorization-server metadata, issuer-selection proof, network, resource-
indicator, and resource-endpoint bindings; fixed effect provider/package/artifact;
authority-scope and grant digests; operation lease and mutation-fence revisions;
dispatch commitment; and the final currentness observation. It contains no
credential value or reference. A scope-ineligible response, malformed or
ambiguous scope evidence, post-dispatch currentness drift, failed quarantine,
or any mismatched precondition produces no such fact. Reconciliation cannot
create or repair this validation fact.

### Credential Reconciliation Never Repeats The Exchange

Recovery is one host-owned, idempotent, local-only reconciliation keyed by the
exact attempt, expected revisions, candidate coordinate, and current
authorization generation. It performs no metadata, authorization, token, MCP,
or other provider request.

The standard local host holds a nonblocking POSIX advisory lock on one private,
empty per-authorization file while it owns active ceremony, callback, refresh,
or reconciliation work. The descriptor is close-on-exec and the file is never
unlinked; its regular-file type, owner, mode, link count, empty contents and
named inode are checked. It contains no PID, credential or canonical state.
Recovery must acquire this same lock before local mutations. A callback may
wait at most five seconds for the initiating context to close; elapsed time
never takes a held lock or durable lease. Process exit releases the descriptor,
but only the canonical evidence below can permit reconciliation. This is
cooperating-host liveness coordination within the local trust model.

The dispatch deadline bounds the original network effect. It is never extended
or reused to send another request. Local completion of an already eligible
code-exchange or refresh candidate may occur after that deadline only while
the exact original writer, validation, pointer and authority parents still
match and the candidate itself remains unexpired. The host must reacquire the
owner lock and revalidate the original provider artifact, source, registration,
recipient and applicable maintenance grant. This local publication entry cannot
create an eligible validation or reserve a new effect. An already committed
publication can finish its local cleanup and settlement without reopening its
credential bundle.

Recovery applies this closed order:

1. if the durable current pointer and a matching publication-eligible
   validation plus completion fact already identify the candidate, settle the
   attempt as completed without rewriting credentials;
2. if the complete candidate bundle and its exact publication-eligible
   validation fact exist, every committed field above matches, the exact
   expected prior revision remains current, all original scope, grant,
registration, adapter, protected-resource metadata, complete authorization-
server candidate set, authorization-server metadata, issuer-selection proof,
network, resource-indicator, resource-endpoint, provider/package,
   currentness, lease, and fence preconditions revalidate, and no competing
   authorization or refresh has committed, perform only the missing local CAS
   publication and then settle `ready`;
3. if durable dispatch evidence proves that no exchange request left the host
   and no candidate bundle exists, abandon the attempt and retain the prior
   proven state; or
4. otherwise preserve the quarantine and `outcome_unknown` state.

For an abandoned attempt without an eligible candidate, the local owner checks
the exact saved dispatch prefix before cleanup. A possibly dispatched token
mutation is preserved as unknown with its candidate inventory quarantined.
For an undispatched attempt, an unexpected existing credential coordinate
prevents a no-effect claim; recovery cannot delete it to manufacture absence.
Pending browser state may be retired locally. Only proven absence of all of
that attempt's noncurrent coordinates allows its no-effect settlement. Any
changed operation, effect, validation, pointer, binding or disconnect fence
invalidates this local closure; no timeout supplies ownership.

Absence of a candidate after possible exchange does not prove that a rotating
refresh token remains valid. A changed pointer, competing operation, malformed
bundle, uncertain vault read, or mismatched revision is not reconciled by
choosing either token set. Recovery never calls the token endpoint again.
Known-ineligible or stale candidates have no publication-eligible fact and stay
in their existing quarantine and `action_required` or `outcome_unknown` state;
reconciliation never upgrades them by inspecting credential contents.
Only a new explicit authorization-code ceremony may supersede an unresolved
remote mutation; after its new generation commits, quarantined predecessors
may be retired best-effort.

### One Credential-Mutation Lease Fences Every Writer

Before creating browser state, sending a token request, publishing a candidate
bundle, reconciling, or deleting credential custody, the coordinator acquires
one durable CAS lease for the exact authorization. The lease binds operation
kind, operation id, owner generation, expected connection and authorization
revisions, expiry, and credential-mutation fence revision. Every callback,
vault write, pointer publication, and terminal transition revalidates that same
lease. Another authorize, reauthorize, refresh, reconcile, or disconnect
request returns the current bounded in-progress status; it never starts a
second writer.

Disconnect cannot overtake an exchange that may be in flight. It first fences
new tool and refresh admission, then waits for the existing bounded owner to
settle or enter the closed reconciliation path. Only after no live writer can
publish does disconnect acquire a new lease generation and delete every
non-deleted inventory coordinate across all generations: pending PKCE/state,
reserved or written candidates, current, superseded-unretired, quarantined, and
deletion-pending. Only exact proof for the complete inventory permits
`disconnected`; failed or uncertain deletion retains the entries and unresolved
state. A late or stale callback cannot win the new generation's CAS; material returned after a
possibly dispatched exchange remains quarantined and forces reconciliation
rather than resurrecting authorization. Connection disablement, deletion, and
authorization replacement advance the same fence so every older writer loses
publication authority. Connection deletion applies the same complete inventory
and proof rule before it may claim OAuth custody removal.

The initial `disconnect.requested` fact is an operator-owned admission fence,
recorded before waiting for a live owner. Its request brane has a typed relation
to the authorization. It identifies one future disconnect operation, the exact
connection and observed authorization revision, and the request time. Repeating
the command resumes that request; it does not create another writer or extend
an old effect deadline. New effects, publication, credential reservations and
resource dispatch are denied. A resource dispatch whose canonical marker
precedes the request can finish under its unchanged pointer and use fence.
Disconnect still cannot acquire its mutation lease while that use remains held.

After acquiring the host owner lock, local closure of an interrupted predecessor
preserves its actual dispatch classification. An unpublished, possibly dispatched
token mutation settles unknown with its entire reserved or written candidate
quarantined; disconnect does not invent an eligible validation or publish it.
A pending or provably undispatched attempt can settle no-effect only after
proving its own candidate/pending coordinates absent. A publication already
committed before the disconnect request can finish its local pending cleanup
and known settlement. These closures do not grant further effect authority.

Under the new disconnect lease, `disconnect.retired` commits the exact inventory
commitment, prior binding/pointer digests and their projection revisions. The
same transaction clears both current projections, advances their revisions,
and places every remaining coordinate in `deletion_pending`. It cannot yet
claim `disconnected`. Inventory commitments fold sorted canonical reservation,
status and revision metadata, so old generations are never omitted because of
a fixed JSON list limit. Each exact local coordinate is checked, deleted when
present, and independently checked for absence. An uncertain deletion leaves
its entry pending. Resuming first checks for absence and does not repeat a
deletion already proved unnecessary. The final `disconnect.proven` commitment
joins the retirement and complete deleted inventory. Only then does the
operation settle `succeeded` with `credentials_removed` and the authorization
become `disconnected`. Historical bindings, outcomes, approvals and quarantine
facts remain inspectable; this is local custody removal, not remote revocation.

Connection deletion invokes that same explicit cleanup before changing its
metadata. If a writer, resource use, or uncertain deletion still prevents proof,
the connection remains undeleted and the disconnect request remains visible.
The final connection deletion transaction rechecks the complete removal proof,
empty current projections and idle lease while holding the SQLite writer. A
new ceremony that wins between cleanup and this transaction therefore prevents
deletion; a ceremony arriving afterward encounters the deleted connection and
cannot publish or create custody.

### Refresh Is Single-Flight And Fenced Before Tool Dispatch

When expiry is known, the application refreshes before admitting a dependent
provider dispatch. One in-process single-flight owner coordinates waiters for
the exact authorization and expected credential revision; a durable operation
reservation and CAS remain authoritative across crashes and competing
processes. Waiters consume their own deadlines, then reread and revalidate the
new projection. They never start independent refreshes.

Connection update, disablement, deletion, authorization replacement, scope
change, principal change, or provider drift during refresh makes publication
lose its CAS and prevents tool dispatch. A proven `invalid_grant`, unusable
refresh credential, or absent required scope becomes `action_required` unless
the exact host-parsed standardized provider result independently proves
provider-side revocation; only
that stronger evidence becomes `revoked`.

A 401, 403, OAuth error string, remote header, plugin claim, or adapter result
is diagnosis and never by itself proves that the protected request had no
effect. V1 performs no reactive refresh, scope step-up, or automatic replay
after a protected-resource dispatch. When a trusted typed leaf contract
independently proves `no_effect`, the exact tool becomes `action_required` and
the user may perform a new explicit reauthorization ceremony and later start a
new Run. Without that proof, ADR-159's tool-effect `outcome_unknown` rule
applies. Arbitrary MCP can never obtain no-effect or replay authority from a
401/403 or remote protocol result. A timeout, disconnect, malformed response,
or lost custody after possible tool dispatch also never permits replay.

Any scope change, including a future operator-approved wider registration or
reauthorization, creates a new authorization generation, stales the old profile
and grants, and requires explicit profile rebinding and regranting. Refresh-
token rotation is itself an external mutation: uncertain
token-endpoint settlement, post-exchange CAS loss, or local publication
uncertainty becomes authorization `outcome_unknown`, never `action_required`,
and Core does not replay the refresh.

Provider failure codes and HTTP statuses are diagnosis, not retry authority.
The only v1 transport retry occurs inside a fixed OAuth metadata or token
effect before its host dispatch marker and requires proof that no request byte
left; protected-resource requests are never replayed here.

A trusted local Cancel action is admitted only while the exact pending
authorization-code operation proves that its code-exchange dispatch marker is
unconsumed and no token-request byte left. Under the current writer lease it
CAS-invalidates the one-use state, PKCE bundle, launch material, callback
admission, metadata-discovery and ceremony approvals, queues proven cleanup,
and returns to the operation's exact predecessor lifecycle state. Browser
navigation or provider-side consent may already have happened and is not
claimed to be rolled back. If token exchange may have left, Cancel is refused
as rollback: the attempt follows settlement or `outcome_unknown`
reconciliation, preserving every candidate and predecessor quarantine.

Restart is a new explicit Connect or reauthorize command, never a replay. It
requires a fresh operation and lease generation, discovery approval and
observations, issuer-selection proof, ceremony approval, state, PKCE verifier,
authorization URL, callback admission, and effect seals. Old callbacks and
codes remain invalid. An earlier `outcome_unknown` predecessor stays preserved
unless the fresh replacement generation actually commits under the rules
above. No surface may implement restart by resubmitting an old request,
refreshing an authorization URL, or reusing browser state.

### Reauthorization Does Not Resume The Current Run

If authorization is absent, disconnected, expired without safe refresh,
revoked, or a proven-no-effect protected request requires a new ceremony, the new Agent-tool profile
receives a sanitized `user_action_required` observation with
`effect_certainty=no_effect`. Authorization `outcome_unknown` instead produces
an `unavailable` tool observation with the distinct sanitized
`authorization_reconciliation_required` reason and
`recovery=tool_disabled_for_run`; it is not relabelled as `action_required` or
as a tool-effect `outcome_unknown`. In either case the exact tool is disabled
for that Run; unrelated tools and model inference may continue, and the turn
may complete with a durable limitation receipt because either no protected-
resource dispatch occurred or exact trusted typed evidence proves that no tool
effect remains possible. After a protected-resource dispatch this conclusion
depends on that no-effect evidence, never on a claim that the dispatch fence was
unconsumed.

The Shell or CLI may then reconnect the exact connection. Successful
reauthorization restores authorization readiness only. Because it creates a
new generation and binding, the user must explicitly rebind the saved profile
and grant its newly derived exact scope set before a newly prepared turn is
eligible. It does not replay the failed call or resume the previous Run. Honest
cross-restart, mid-Run pause and resume would require a separately accepted
Agent checkpoint contract and is outside this first lifecycle.

The non-canonical readiness overlay reports `ready`, `authorization_required`,
`refreshing`, `user_action_required`, `disconnected`, `revoked`,
`temporarily_unavailable`, `drifted`, or `outcome_unknown` before a predictably doomed Run. A custom
OAuth connection without an exact adapter, profile, prevalidated client
registration, current credential binding, or completed bounded catalog check
is `temporarily_unavailable` or `drifted` with a closed reason; it is never advertised as partially
ready. Readiness reads no token value and grants no authority. Health or
successful metadata discovery is evidence only, never authorization truth.

### Surface And Inspection Boundary

HTTP, CLI, and Shell use one transport-neutral application coordinator. They
may start, inspect, wait for, cancel or restart an eligible pending ceremony,
and explicitly disconnect a local authorization;
they cannot supply scopes, issuer, token endpoint, redirect URI, authorization
code, token, secret reference, or provider request. A disconnect command first
fences new use and then applies the complete custody-inventory deletion protocol
above. Only proven removal of every non-deleted entry commits `disconnected`;
uncertain removal retains quarantine and cannot claim disconnection. The first
version neither claims nor automatically attempts remote token revocation, and
therefore never writes `revoked` for a local disconnect.

All public diagnostics are closed, bounded, sanitized, and `no-store`. Safe
activity may say that a connection is refreshing or needs reconnection, but
live activity is not authorization truth. Only event-derived authorization and
operation projections provide durable inspection.

The only new plugin-facing leaves are
`branespace.plugin_api.contracts.connection_authorization_oauth_v1` and
`branespace.plugin_api.runtime.connection_authorization_v1`. The contract leaf
exports frozen identities, value types, and validators for the authorization
profile; public-metadata adapter facet and adapter request/result; inert client-
registration declaration, validated registration record and selection;
complete authorization-server candidate set and issuer-selection proof;
endpoint/resource bindings; typed protected-resource policy, dispatch-marker
shape and compatibility facet; and
every contract, semantics, request, and response member of the four
exact ADR-117 packages `connection.authorization.oauth.metadata.read.v1`,
`connection.authorization.oauth.browser.launch.v1`,
`connection.authorization.oauth.code.exchange.v1`, and
`connection.authorization.oauth.token.refresh.v1`. Their typed effect requests
and results are closed, serializable, metadata-only operation-affine values.
Any code, verifier, client authentication, token, or token-response material
crosses only the nonserializable runtime context/result-sink wrappers and is
invalid after settlement; none is an ADR-117 package field. The activated first-party
plugin can therefore implement and register all four providers using only the
public plugin API, without importing Core-private coordinators or services.

The runtime leaf exposes only the pure metadata-normalization callable; the
frozen `OAuthProtectedResourceContext` protocol with its one-use dispatch
marker, approved-address binding, no-argument access-token accessor, and one-use
raw-response-admission method for an already admitted typed provider; and the frozen
`OAuthEffectContext`/`OAuthEffectTransport`/`OAuthEffectResultSink` protocols
and their closed nonserializable private-result wrappers used only by the four
fixed first-party providers. Importing those protocols grants nothing; Core
issues an implementation only after the dedicated effect-invocation path admits
the exact fixed provider and operation. Both leaves have closed
`__all__` exports and expose no coordinator, generic network client, arbitrary
browser or callback, operation store, reusable token response, credential
reference, vault, connection resolver, event writer, or generic authorization
dispatcher. Private bundle protocols remain host-internal.

### Compatibility And Initial Scope

Static-secret connections and their existing records, digests, routes,
commands, and providers remain unchanged. A provider opts into OAuth only by
claiming the exact protected-resource compatibility facet and profile; the pure
public-metadata adapter remains an independently selected contribution, while
the host effects use the four fixed packages above. No migration seeds
credentials, marks an existing connection ready, grants a capability, or
reinterprets a static secret as OAuth.
Existing direct typed static-secret calls remain under their current trusted-
provider contract and are outside this decision's bearer-response membrane;
this decision neither classifies their arbitrary secret names nor advertises
them as ADR-159 function tools.

The first implementation supports remote HTTPS authorization with a
prevalidated client-registration record and explicit current selection,
Authorization Code plus PKCE, exactly one RFC 8707 resource indicator,
metadata-conditional RFC 9207 response validation, Bearer access tokens, proactive pre-dispatch refresh,
the strict public control-plane and typed/MCP data-plane policies above, and
explicit reconnect.
It excludes reactive refresh/replay, runtime scope step-up, local stdio MCP,
device code, password grants, token
exchange, provider token passthrough, arbitrary headers, custom redirects,
unreviewed or confidential dynamic client registration, remote token revocation, background
account sync, private-network endpoints, and same-Run continuation after
reauthorization.

## Frozen standard authorization profile

The profile-publication clarification on 2026-09-08 fixes the sole v1 profile's
closed, inert payload:

```json
{
  "schema_id": "connection.authorization.oauth.authorization_code_pkce.v1",
  "schema_version": 1,
  "steward_plugin_id": "ai.branespace.core.connections",
  "grant_type": "authorization_code",
  "response_type": "code",
  "pkce_method": "S256",
  "scope_derivation_policy": "default",
  "audience_mechanism": "rfc8707_single_resource",
  "issuer_response_validation": "rfc9207_required"
}
```

Its digest is H(profile schema id, complete payload). The exact value is
`sha256:df100c4409d11acd01c074b8f12bd9d2f52a360314130f7b9f63da23aecd1253`.
Only the fixed steward may stage one profile. Runtime publication verifies its
exact activated manifest, runtime artifact and all four frozen public packages;
a rejected contribution publishes no profile. The profile's digest excludes
activation provenance. The separate host runtime facet retains that provenance,
and every current-profile lookup requires the same complete active runtime
owner. Importing the value, finding an inert manifest, or retaining a stale
facet supplies no current profile or authority. This publication is metadata;
effect readiness still separately requires each exact provider, package, policy
and operation approval.

## Frozen registration records and slot revisions

The registration-field clarification on 2026-09-08 fixes the closed encoding of
the already required immutable record and inert declaration. Both contain
`schema_id`, exact integer `schema_version=1`, and these shared configuration
fields. Record digests exclude no configuration or provenance field.

```json
[
  "allowed_scopes", "audience_mechanism", "authorization_profile_digest",
  "authorization_profile_id", "callback_uri", "client_class", "client_id",
  "client_secret_requirement", "connection_type_declaration_digest",
  "connection_type_id", "default_scopes", "endpoint_setting_field", "issuer",
  "issuer_response_validation", "protected_resource", "scope_derivation_policy",
  "token_endpoint_auth_method"
]
```

The declaration additionally requires `declaration_id`, `declaring_plugin_id`,
and `release_coordinate`. The host catalog record instead requires
`registration_id`, `slot_digest`, and one `origin`. Unknown fields reject.
The release coordinate is the exact declaring manifest's version string, bound
downstream with that activated manifest's digest and the independently computed
declaration digest. The declaration never includes its containing manifest
digest or a downstream registration or observation coordinate.

`plugin_declaration` origin contains exactly `origin_class`,
`declaring_plugin_id`, `release_coordinate`, `activated_manifest_digest`,
`declaration_id`, and `declaration_digest`. `local_operator` origin contains
exactly `origin_class`, `remote_source_brane_id`, `source_revision`,
`source_content_digest`, `source_relation_digest`, and `command_operation_id`.
The latter relation digest is the source's existing connection relation, not
the new registration/source relation. Its source parent must be a custom
remote-source brane. The record's separate immutable relation uses roles
`registration` and `source`, in that order, and UUIDv5(registration UUID,
`connection.authorization.oauth.client_registration.source.v1`) as its id.
Plugin-origin records have no such relation. Origin admission must independently
validate the exact active owner declaration or controlling-terminal source
ceremony before publication; constructing a structurally valid record does not
perform that admission.

The v1 resource constraint is one exact canonical `protected_resource` URI.
There is no wildcard or remotely supplied resource list. The issuer is one
exact canonical issuer. The callback is a canonical HTTP loopback URI using
`127.0.0.1` or `[::1]`, an explicit canonical port, and a nonempty canonical
path, with no userinfo, query or fragment. Host admission additionally requires
its exact fixed callback; a structurally valid path is not a caller-selected
route. Client id uses bounded printable ASCII. Endpoint field uses one bounded
top-level identifier (`[A-Za-z_][A-Za-z0-9_]*`), checked against the exact source/
connection-type declaration. Scope arrays are sorted, unique OAuth scope tokens,
at most 64 of at most 128 ASCII bytes; empty sets are allowed. A public client
requires method `none` and null secret requirement. A confidential client
requires exactly basic or post authentication and a named requirement validated
by the existing connection contract, never a secret reference or value.

`slot_digest` is H(`connection.authorization.oauth.client_registration.slot.v1`,
the closed slot object). Plugin slot fields are `origin_class`,
`declaring_plugin_id`, `connection_type_id`, and `declaration_id`; operator slot
fields are `origin_class` and `remote_source_brane_id`. Source/release revisions,
activation digests, registration ids and downstream selections are not slot
keys. A slot has a monotone revision starting at zero and a nullable current
`{registration_id, record_digest}` coordinate. Each publication or retirement
advances that slot revision once. An emptied slot retains its revision, so an
old empty-slot expectation cannot win after publication and retirement.

The event base subject field is `subject_id`, equal to `registration_id` for
these two events. An immutable record's publication uses revision 1 with
expected_revision 0; its sole retirement uses revision 2 with
expected_revision 1. Publication's `expected_catalog_current` is exactly
`{revision, current}` for the slot; `current` is null or the exact two-field
registration coordinate above. The separate `supersedes_registration_id_and_digest`
must equal it. One publication atomically updates currentness; retirement must
name the exact current record. No publication identity can recur, including in
another slot. An identical already committed publication may return historical
metadata without another event, origin admission, or revival of currentness.
Only the original full payload and actor match qualifies as identical.

The slot table is rebuildable acceleration, checked against canonical replay on
read. Publication, registration brane/source relation, and slot update share one
scoped transaction. Reads reject missing or mismatched projections until explicit
rebuild. Rebuild reconstructs only metadata from complete validated events and
never reruns origin admission or changes registration eligibility. No credential
or authorization state is seeded by the registration projection migration.

## Frozen registration selections

The selection-record clarification on 2026-09-08 fixes the existing downstream
selection's closed metadata encoding. This value never authorizes an effect or
proves currentness merely by construction. Its complete fields and the exact
typed-parent branch are:

```json
{
  "record_fields": [
    "schema_id", "schema_version", "selection_id", "revision", "slot_digest",
    "consumer_class", "consumer_binding", "connection_id", "connection_revision",
    "connection_binding_digest", "connection_type_id", "connection_type_declaration_digest",
    "authorization_profile_id", "authorization_profile_digest", "registration_id", "registration_record_digest",
    "presenter_origin", "presenter_session_id", "options_snapshot_id", "options_snapshot_digest",
    "option_id", "option_expires_at_epoch_ms", "nonce"
  ],
  "typed_parent_fields": [
    "capability_name", "provider_id", "provider_plugin_id", "activated_manifest_digest", "runtime_artifact_revision",
    "contract_steward_plugin_id", "contract_id", "contract_digest",
    "typed_contract_policy_digest", "protected_resource_compatibility_facet_digest"
  ]
}
```

The schema id is `connection.authorization.oauth.client_registration_selection.v1`
and schema version is integer 1. `selection_id`, `registration_id`,
`options_snapshot_id` and `option_id` are canonical UUIDs. `revision`,
`connection_revision` and `option_expires_at_epoch_ms` are positive signed-64
integers. Hashes use the existing lowercase SHA-256 encoding. The profile is the
sole v1 profile; current profile and registration compatibility are separate
host checks. `nonce` is exactly 64 lowercase hexadecimal characters.

For `remote_mcp`, `consumer_binding` contains exactly `remote_source_binding`
and `remote_source_binding_digest`. The full binding uses the Accepted ADR-159
normalized source contract, must be OAuth, and must match the outer type and
profile coordinates; its independently computed digest must match. For
`typed_capability`, only the ten named typed-parent fields are present, with
exact bounded public identifiers and digests. The outer type, profile and
connection binding apply to both variants. Mixed or unknown fields reject.

The normalized consumer digest preserves `remote_source_binding_digest` for
MCP. For a typed consumer it is
H(`connection.authorization.oauth.typed_consumer_binding.v1`, the closed
ten-field `consumer_binding`). Shared ephemeral adapter options name
`consumer_class` and `consumer_binding_digest`; the recipient-acceptance
projection's existing `source_binding_digest` carries that normalized digest.
This does not change any MCP recipient-acceptance preimage.

`presenter_origin` is `local.cli` with a null `presenter_session_id`, or
`local.http` with the trusted presenter's canonical session UUID. The snapshot
digest commits the exact offered options; its id, chosen option, nonce and
expiry are retained as selection provenance. Admission must verify the
host-issued snapshot against the actual presenter and current parents, consume
the exact choice once and check expiry before publication. Historical decoding
does not reapply the snapshot's clock or turn it into runtime authority.

The controlling-terminal custom-source command prepares and consumes its
snapshot within one host operation. Its snapshot digest uses
H(`connection.authorization.oauth.client_registration_options.v1`, complete
snapshot). That snapshot contains the schema id/version, random `snapshot_id`,
consumer and exact connection/type/profile coordinates above, the public
`protected_resource_endpoint`, presenter origin/session, `expires_at_epoch_ms`,
nonce, `expected_slot` (slot digest, monotone revision and exact current
selection id/digest or null), and `options`. Each option binds a random
`option_id`, the full `registration_record` and its independent
`registration_record_digest`. For this single-slot operator origin the only
compatible current record is offered; its absence is non-ready and its sole
presence still requires an explicit choice. The snapshot is bounded to 65,536
bytes and immutable. It is created from current host facts, not accepted from
CLI flags or remote input. The resulting selection keeps only its commitment
and chosen coordinates; the snapshot is not a second durable object or an
approval for either OAuth effect phase.

`slot_digest` is H(`connection.authorization.oauth.client_registration_selection.slot.v1`,
`{consumer_class, connection_id, source_id}`) for a remote consumer, or the same
domain with `{consumer_class, connection_id, provider_plugin_id, provider_id}`
for a typed consumer. Revisions, artifacts, registrations and option coordinates
are provenance, not slot keys. Each published selection is immutable with a
fresh UUID and the next slot revision; a current-pointer change or clear never
mutates or revives its predecessor. The record digest is H(schema id, complete
payload). All record values are immutable snapshots bounded to 32,768 bytes.

The host's selection journal uses the same neutral exact-predecessor slot rule
as the client catalog. The slot's internal immutable-record coordinate is
encoded here as `{selection_id, record_digest}`. A published event's subject is
the new selection UUID with subject revision 1 and expected revision 0; the
record's `revision` is instead the next monotone slot revision. Clearing targets
the exact current selection with subject revision 2 and expected revision 1,
increments the slot revision and retains its immutable record. Cleared or
superseded UUIDs are never reused. The explicit `expected_slot_revision` prevents
an emptied slot from accepting stale preparation. Publishing and clearing append
one event atomically under the exact current slot and trusted command/option
admission. Historical replay never reruns the presenter or grants authority.

Each selection is a brane of its record schema type. Its publication creates
one `connection.authorization.oauth.client_registration_selection.registration.v1`
relation with ordered brane participants `selection` (position 1) and
`registration` (position 2); the relation id is UUIDv5 of the selection UUID and
that relation type, and its source event is the selection publication. The
selected registration publication and the named canonical connection revision
must precede selection publication and match its repeated coordinates. A custom
source parent is checked against its canonical history at that publication.
Reads retain these historical joins after current parents change. The current
slot may be computed directly from canonical events; no separate pointer table
is required. Graph repair rebuilds only from those events and never replaces
an unrelated brane or relation sharing an identity.

## Frozen resource and endpoint commitments

The discovery-input clarification on 2026-09-08 closes preimages of the already
required deterministic local projections. None is a registration, issuer
selection, approval, generation publication, credential or effect grant.
Their ancestors are the exact canonical connection, registration and explicit
registration-selection facts; raw remote documents are not inputs. Rebuilding
these projections supplies no live currentness. Their containing authority
must independently repeat the complete local parent and runtime joins.

The protected-resource digest is H(`connection.authorization.oauth.protected_resource.v1`,
`{schema_version:1, protected_resource}`) over the exact canonical resource.
The registration-issuer digest is H(`connection.authorization.oauth.registration_issuer.v1`,
`{schema_version:1, issuer}`) over the registration's exact canonical issuer;
the optional empty issuer path retains its existing simple-string semantics.
The endpoint digest keeps the existing MCP encoding
H(`connection.endpoint.v1`, `{schema_version:1, endpoint}`).

The `connection.authorization.oauth.resource_indicator.v1` record has exactly
`schema_id`, `schema_version=1`, `authorization_profile_id`,
`authorization_profile_digest`, `audience_mechanism=rfc8707_single_resource`,
`registration_selection_digest`, `registration_record_digest`,
`protected_resource`, `protected_resource_digest`. It uses the fixed standard
profile. The selected registration id/digest, type and profile must match the
selection before construction. Its digest is H(schema id, complete record).

The `connection.authorization.oauth.endpoint_projection.v1` record has exactly
`schema_id`, `schema_version=1`, `connection_type_id`,
`connection_type_declaration_digest`, `endpoint_field_projection_digest`,
`endpoint`, `endpoint_digest`. It accepts only the frozen canonical HTTPS
endpoint encoding and independently recomputes the endpoint digest. For MCP,
every shared declared-field and endpoint coordinate must equal the independent
`agent.tool.remote_endpoint_projection.v1` record; that record must itself be
`streamable_http` and `oauth_bearer`. These two domain-separated record digests
are distinct; correspondence never permits a different field or destination.
For typed consumers the endpoint field must be required, nonsecret, and a
string bounded to 2,048 characters in the exact activated connection type.
Its field projection digest is
H(`connection.authorization.oauth.typed_endpoint_field_projection.v1`,
`{connection_type_id, connection_type_declaration_digest, endpoint_setting_field}`).
The host reads the canonical endpoint from that exact connection's validated
settings. It never constructs a remote-MCP source for the typed consumer.
The projection digest is H(schema id, complete record).

The `connection.authorization.oauth.resource_endpoint_binding.v1` record has
exactly `schema_id`, `schema_version=1`, `authorization_id`, `generation`,
`connection_binding_digest`, `registration_selection_digest`,
`registration_record_digest`, `authorization_profile_id`,
`authorization_profile_digest`, `protected_resource_digest`,
`audience_mechanism=rfc8707_single_resource`, `resource_indicator_digest`,
`endpoint_projection_digest`, `endpoint_digest`, `match_policy_id`,
`canonical_origin_digest`, `resource_path_digest`, `endpoint_path_digest`.
The sole match-policy id is
`connection.authorization.oauth.same_origin_segment_path.v1`. The existing
same-origin and equal-or-slash-descendant path check must succeed before
construction; each use recomputes the record from the exact parents. The
canonical origin digest is H(`connection.authorization.oauth.canonical_origin.v1`,
`{scheme:"https", host, effective_port}`), with an omitted HTTPS port represented
by integer 443. Both path digests use
H(`connection.authorization.oauth.canonical_path.v1`, `{path}`), preserving the
already canonical percent-encoded path. The binding digest is H(schema id,
complete record); it is not included in its own preimage.

Authorization id uses the canonical UUID grammar and generation is a positive
signed-64-bit integer. The generation is supplied by the authorization's exact
admitted attempt and inventory ancestry; this projection cannot reserve or
publish one. A proposed binding in the discovery review does not create a
credential generation. No lease/generation alias or independent counter is
introduced. The first review's parent digests commit deterministic projections
from its local ancestors, rather than an omitted independent canonical record.
These three complete records are each bounded to 8 KiB; unknown fields, Boolean
integers, changed resource bytes and different digest encodings reject.

The fixed public fixture below commits complete records. Its ancestor digests
are inert test coordinates, never evidence of activation or consent.

```json
{
  "binding": {
    "digest": "sha256:ddaad51ec40249b84bdb3ca731ba5d91a8f48fe51cd9d1a384438b1d963e7ca0",
    "record": {
      "audience_mechanism": "rfc8707_single_resource",
      "authorization_id": "00000000-0000-4000-8000-000000000078",
      "authorization_profile_digest": "sha256:df100c4409d11acd01c074b8f12bd9d2f52a360314130f7b9f63da23aecd1253",
      "authorization_profile_id": "connection.authorization.oauth.authorization_code_pkce.v1",
      "canonical_origin_digest": "sha256:dce7327636022fa50563d2f2750a07c023aaef5b4cdb1c945ba9f0edddefce6b",
      "connection_binding_digest": "sha256:1111111111111111111111111111111111111111111111111111111111111111",
      "endpoint_digest": "sha256:fb5992bf9b060fe18cff6a47135ac555185d1a68350d83bfecc87d5bfbd2f99c",
      "endpoint_path_digest": "sha256:1a4f113f018f37b2fbbf293d154b67345ee864a88e45aa2c979ecd467d71dd7e",
      "endpoint_projection_digest": "sha256:14b39249f60989f2125911f161bd3ed09dfc5733c290672dd940b28362f2959d",
      "generation": 1,
      "match_policy_id": "connection.authorization.oauth.same_origin_segment_path.v1",
      "protected_resource_digest": "sha256:169cdc6e097f18ca4fdb641f24ee3e31bed17ee557e71e0c3726a1c7538585ee",
      "registration_record_digest": "sha256:9ca115ccedd47ed8f4fa8a2354d93cfcb61af80906d22f0e89f569da206b566e",
      "registration_selection_digest": "sha256:695c18692e8f667a5878f2eaa026294a09938e90b643a326c54e60a68205f1dd",
      "resource_indicator_digest": "sha256:7ec99aeced75f8c875ac8dd078f29675c209e36476960b31910d985fe831872f",
      "resource_path_digest": "sha256:a69cb017ea5cecd78f83c12b1433170c77465666be52e5dcc3c75bc1790332c0",
      "schema_id": "connection.authorization.oauth.resource_endpoint_binding.v1",
      "schema_version": 1
    }
  },
  "endpoint_projection": {
    "digest": "sha256:14b39249f60989f2125911f161bd3ed09dfc5733c290672dd940b28362f2959d",
    "record": {
      "connection_type_declaration_digest": "sha256:1111111111111111111111111111111111111111111111111111111111111111",
      "connection_type_id": "fixture.connection",
      "endpoint": "https://resource.example/workspace/mcp",
      "endpoint_digest": "sha256:fb5992bf9b060fe18cff6a47135ac555185d1a68350d83bfecc87d5bfbd2f99c",
      "endpoint_field_projection_digest": "sha256:740370ecf58a04a7f6e4e55cf354c3b97364069be10e2dfd9d28ef6c8c63bf66",
      "schema_id": "connection.authorization.oauth.endpoint_projection.v1",
      "schema_version": 1
    }
  },
  "indicator": {
    "digest": "sha256:7ec99aeced75f8c875ac8dd078f29675c209e36476960b31910d985fe831872f",
    "record": {
      "audience_mechanism": "rfc8707_single_resource",
      "authorization_profile_digest": "sha256:df100c4409d11acd01c074b8f12bd9d2f52a360314130f7b9f63da23aecd1253",
      "authorization_profile_id": "connection.authorization.oauth.authorization_code_pkce.v1",
      "protected_resource": "https://resource.example/workspace",
      "protected_resource_digest": "sha256:169cdc6e097f18ca4fdb641f24ee3e31bed17ee557e71e0c3726a1c7538585ee",
      "registration_record_digest": "sha256:9ca115ccedd47ed8f4fa8a2354d93cfcb61af80906d22f0e89f569da206b566e",
      "registration_selection_digest": "sha256:695c18692e8f667a5878f2eaa026294a09938e90b643a326c54e60a68205f1dd",
      "schema_id": "connection.authorization.oauth.resource_indicator.v1",
      "schema_version": 1
    }
  },
  "issuer_digest": "sha256:08ebe2cd372dcb18559e28ceef282690cf2e5faec2af2afc3602f15341c9301c"
}
```

## Frozen public metadata normalization

The adapter-descriptor clarification on 2026-09-08 fixes the already required
descriptor and schema commitments without adding a protocol, fallback or effect.
The public request/result schema commitments are H(schema id + `.schema.v1`,
their closed shape descriptor). Each shape names its complete required envelope
fields, constant schema/profile fields, digest fields, bounded connection-type
text, public document fields and both role vocabularies, plus the existing
128-KiB/depth-16/node-4096 bounds. The fixed membrane id
`connection.authorization.oauth.public_metadata_membrane.v1`, integer revision
1, separately binds the standard validation and complete-evidence equality rules
below. Schema and membrane commitments do not register capability packages.

The adapter facet has exactly `schema_id`, `schema_version`, `adapter_id`,
`adapter_plugin_id`, `connection_type_owner_plugin_id`, `connection_type_id`,
`connection_type_declaration_digest`, `authorization_profile_id`,
`authorization_profile_digest`, `membrane_id`, `membrane_revision`,
`request_schema_digest`, `result_schema_digest`, `runtime_contribution_id`, and
`runtime_contribution_digest`. Its schema id is the public adapter-facet identity
above, version 1, and identifiers/digests use the existing bounded encodings.
The type coordinate is exact, never a wildcard. Profile, membrane and schema
coordinates must match this fixed v1 contract. The immutable facet is bounded
to 8,192 bytes and its digest is H(schema id, complete facet).

To avoid a self-reference, `runtime_contribution_digest` is
H(`connection.authorization.oauth.public_metadata_runtime.v1`, every facet field
except `schema_id`, `schema_version`, and `runtime_contribution_digest`). That
release-local descriptor commitment contains neither the containing manifest
nor artifact revision. Host publication separately joins the full facet and
one exact synchronous callable originating in its loaded runtime artifact to
the activated manifest and artifact coordinates. Missing, duplicate or invalid
contributions withhold the whole plugin runtime publication. Same-plugin type
ownership is checked against its activated manifest; cross-plugin type
compatibility remains an exact later join before offering or using an option.
Availability creates no selected adapter, permission, network or credential
access.

The standard profile uses the RFC 9728 `oauth-protected-resource` and RFC 8414
`oauth-authorization-server` well-known suffixes. Each role has one deterministic
candidate: remove a terminating slash from the already canonical resource or
issuer path, then insert `/.well-known/<suffix>` between its authority and that
path. Revalidate the resulting URI under the same 2,048-byte limit. No remote
hint, alternate suffix, origin fallback, or first-success selection adds a
candidate. The configured resource itself still requires a nonempty absolute
path; the issuer may have an empty path. This follows the URI construction in
[RFC 9728 section 3.1](https://www.rfc-editor.org/rfc/rfc9728.html#section-3.1)
and [RFC 8414 section 3.1](https://www.rfc-editor.org/rfc/rfc8414.html#section-3.1).

The fixed first-party parser and host independently validate the bounded raw
JSON. The secretless document projection has the following closed fields.
Its digest is H(`connection.authorization.oauth.public_metadata.document.v1`,
projection); `source_document_digest` is SHA-256 over the complete admitted raw
UTF-8 document bytes, not over a filtered or re-encoded document.

```json
{
  "connection.authorization.oauth.public_metadata.document.v1": [
    "metadata_role", "public_document", "source_document_digest", "source_uri"
  ],
  "connection.authorization.oauth.public_metadata.request.v1": [
    "authorization_profile_digest", "authorization_profile_id",
    "connection_type_declaration_digest", "connection_type_id", "document",
    "schema_id", "schema_version"
  ],
  "connection.authorization.oauth.public_metadata.result.v1": [
    "authorization_profile_digest", "authorization_profile_id",
    "connection_type_declaration_digest", "connection_type_id", "document",
    "schema_id", "schema_version"
  ]
}
```

`metadata_role` is exactly `protected_resource | authorization_server`.
`public_document` for the first role requires `resource` and the complete
original `authorization_servers` array; optional fields are
`bearer_methods_supported` and `scopes_supported`. The server role requires
`issuer`, `authorization_endpoint`, `token_endpoint`, and
`response_types_supported`; optional fields are `grant_types_supported`,
`code_challenge_methods_supported`, `token_endpoint_auth_methods_supported`,
`authorization_response_iss_parameter_supported`, and `scopes_supported`.
Unknown remote extensions are ignored after the entire source passes bounded
strict JSON parsing. They never become adapter fields. Unknown projection or
adapter-envelope fields reject. No dynamic-registration or private-protocol
field crosses this projection.

The resource and server's own issuer retain exact canonical strings; endpoint
fields must satisfy the strict URI parser. The candidate array preserves every
original member and its order. Canonicalization is used only to reject duplicate
identities and later derive the complete sorted host candidate commitment.
Candidate count is 1–16. Other present arrays contain 1–64 distinct bounded
ASCII values of at most 128 bytes each; scope members use the OAuth scope-token
grammar, and response-type members may contain internal spaces. The issuer
response support field is an exact Boolean, never a coerced integer or string.
These are structural facts; a false or omitted support field does not establish
compatibility. The host separately requires true before issuer proof.

The standard no-quirks normalizer returns the exact supplied document and parent
coordinates under the result schema. Host validation compares all fields with
the request, including original candidate order and raw-document commitment.
It rejects filtering, ranking, invented endpoints, changed provenance, or a
different profile or connection type. Standard normalization itself confers no
issuer choice, readiness, provider selection, approval, or effect authority.

The metadata effect transport returns one nonserializable
`OAuthMetadataHttpResponse` affine to the complete exact typed request. Only
bounded status 200 body bytes or status 404 absence are admitted; other statuses
are failures, never fallback evidence. The fixed handler consumes it once and
submits one `OAuthPrivateMetadataResult` through `submit_metadata`. The host
compares that proposal with its independently parsed transport custody, then
returns H(`connection.authorization.oauth.effect_result_sink.v1`, the closed
fields `request_digest`, `metadata_role`, `source_uri`, `outcome`, and
`document_digest`). Outcome is `found | absent`, with null document digest only
for absence. The public package response carries only this commitment and its
existing operation metadata. Exact public/private pairing and currentness must
pass before coordinator release. Import, activation, a constructed wrapper,
parser success, or a digest never admits a dedicated effect.

## Frozen public metadata adapter descriptors

These are the closed shape descriptors and membrane commitment specified above.
The membrane digest is H(membrane id, complete membrane descriptor). The example
adapter uses the exact MCP integration OAuth type and its release-local runtime
identity; activated manifest and artifact coordinates are separate host joins.

```json
{
  "request_schema": {
    "schema_id": "connection.authorization.oauth.public_metadata.request.v1",
    "schema_version": 1,
    "required_fields": [
      "authorization_profile_digest",
      "authorization_profile_id",
      "connection_type_declaration_digest",
      "connection_type_id",
      "document",
      "schema_id",
      "schema_version"
    ],
    "constant_fields": {
      "schema_id": "connection.authorization.oauth.public_metadata.request.v1",
      "schema_version": 1,
      "authorization_profile_id": "connection.authorization.oauth.authorization_code_pkce.v1"
    },
    "digest_fields": [
      "authorization_profile_digest",
      "connection_type_declaration_digest"
    ],
    "bounded_text_fields": {
      "connection_type_id": 255
    },
    "document": {
      "required_fields": [
        "metadata_role",
        "public_document",
        "source_document_digest",
        "source_uri"
      ],
      "role_fields": {
        "protected_resource": {
          "required": [
            "authorization_servers",
            "resource"
          ],
          "optional": [
            "bearer_methods_supported",
            "scopes_supported"
          ]
        },
        "authorization_server": {
          "required": [
            "authorization_endpoint",
            "issuer",
            "response_types_supported",
            "token_endpoint"
          ],
          "optional": [
            "authorization_response_iss_parameter_supported",
            "client_id_metadata_document_supported",
            "code_challenge_methods_supported",
            "grant_types_supported",
            "registration_endpoint",
            "scopes_supported",
            "token_endpoint_auth_methods_supported"
          ]
        }
      }
    },
    "maximum_bytes": 131072,
    "maximum_depth": 16,
    "maximum_nodes": 4096
  },
  "request_schema_digest": "sha256:cd0c28b71f73531948071451f7730d02d4d65afa3d897e0029b2220a9b00c064",
  "result_schema": {
    "schema_id": "connection.authorization.oauth.public_metadata.result.v1",
    "schema_version": 1,
    "required_fields": [
      "authorization_profile_digest",
      "authorization_profile_id",
      "connection_type_declaration_digest",
      "connection_type_id",
      "document",
      "schema_id",
      "schema_version"
    ],
    "constant_fields": {
      "schema_id": "connection.authorization.oauth.public_metadata.result.v1",
      "schema_version": 1,
      "authorization_profile_id": "connection.authorization.oauth.authorization_code_pkce.v1"
    },
    "digest_fields": [
      "authorization_profile_digest",
      "connection_type_declaration_digest"
    ],
    "bounded_text_fields": {
      "connection_type_id": 255
    },
    "document": {
      "required_fields": [
        "metadata_role",
        "public_document",
        "source_document_digest",
        "source_uri"
      ],
      "role_fields": {
        "protected_resource": {
          "required": [
            "authorization_servers",
            "resource"
          ],
          "optional": [
            "bearer_methods_supported",
            "scopes_supported"
          ]
        },
        "authorization_server": {
          "required": [
            "authorization_endpoint",
            "issuer",
            "response_types_supported",
            "token_endpoint"
          ],
          "optional": [
            "authorization_response_iss_parameter_supported",
            "client_id_metadata_document_supported",
            "code_challenge_methods_supported",
            "grant_types_supported",
            "registration_endpoint",
            "scopes_supported",
            "token_endpoint_auth_methods_supported"
          ]
        }
      }
    },
    "maximum_bytes": 131072,
    "maximum_depth": 16,
    "maximum_nodes": 4096
  },
  "result_schema_digest": "sha256:fa2d14bbfc95ff1d6b60f1798634a2e6f5b81cde6be54ab56296bc112f548312",
  "membrane": {
    "schema_id": "connection.authorization.oauth.public_metadata_membrane.v1",
    "revision": 1,
    "request_schema_digest": "sha256:cd0c28b71f73531948071451f7730d02d4d65afa3d897e0029b2220a9b00c064",
    "result_schema_digest": "sha256:fa2d14bbfc95ff1d6b60f1798634a2e6f5b81cde6be54ab56296bc112f548312",
    "authorization_profile_digest": "sha256:df100c4409d11acd01c074b8f12bd9d2f52a360314130f7b9f63da23aecd1253",
    "document_validation": "standard_public_metadata_v1",
    "result_validation": "complete_supplied_evidence_equal_v1"
  },
  "membrane_digest": "sha256:a5f557e3746e3d750ef918b18312b60c9490845a05449472799210449814a094",
  "descriptor_fields": [
    "adapter_id",
    "adapter_plugin_id",
    "authorization_profile_digest",
    "authorization_profile_id",
    "connection_type_declaration_digest",
    "connection_type_id",
    "connection_type_owner_plugin_id",
    "membrane_id",
    "membrane_revision",
    "request_schema_digest",
    "result_schema_digest",
    "runtime_contribution_digest",
    "runtime_contribution_id",
    "schema_id",
    "schema_version"
  ],
  "example_descriptor_digest": "sha256:e0883788e0e757fae49d0b6f611aeaf6dd390aab602b3fdc90d1649d5fcd399a",
  "example_runtime_contribution_digest": "sha256:95cefadd90c913c78a432c013c2bc62664e56e8a787a6c00c8be5c3adccde6a4"
}
```

## Frozen public package inventory

The JSON below is the exact package data, including semantic document bytes.
ADR-117 computes the four recorded digests; implementations must match every
component. JSON formatting outside strings is immaterial. These are additive
packages; all reused request/response schema coordinates keep their exact bytes.

```json
[
  {
    "steward_plugin_id": "ai.branespace.core.connections",
    "package": {
      "contract_id": "connection.authorization.oauth.metadata.read.v1",
      "capability_name": "connection.authorization.oauth.metadata.read",
      "semantic_profile": {
        "profile_id": "connection.authorization.oauth.metadata.read.semantics.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# connection.authorization.oauth.metadata.read.semantics.v1\n\n- Effect: exactly one sealed metadata effect, provided only by the fixed activated ai.branespace.core.connections provider under ADR-160.\n- Authority: dedicated one-shot local-operator initiator under the exact phase-specific consumed approval. Generic invocation and generic payload tracing reject this capability.\n- Custody: request and response contain only operation metadata and commitments. Bounded protocol material crosses nonserializable effect context, sealed transport, and one-use result sink only. No token, state, code, verifier, endpoint body, vault reference, client authentication, or private wrapper is serializable.\n- Protocol: exact prevalidated client registration and pure adapter, Authorization Code plus PKCE S256, one RFC 8707 resource, RFC 9207 response validation according to authenticated server metadata, and distinct strict public network policies. Metadata discovery uses the bounded MCP challenge and RFC 8414/OIDC sequence. Client identity setup has its own reviewed capability. No redirects or automatic replay of an external effect; expanded permissions require fresh consent.\n- Settlement: the sink privately validates one operation-affine result; its exact commitment must match the public response. Provider success cannot publish credentials. The host independently validates custody, eligible candidate fact, lease and pointer CAS; possible unresolved credential mutation remains outcome_unknown without retry."
      },
      "request_schema": {
        "schema_id": "connection.authorization.oauth.metadata.read.request.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "operation_id": {
              "type": "string",
              "minLength": 36,
              "maxLength": 36
            },
            "effect_kind": {
              "type": "string",
              "enum": [
                "metadata"
              ]
            },
            "authority_scope_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "operation_seal_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "deadline_epoch_ms": {
              "type": "integer",
              "minimum": 1,
              "maximum": 9223372036854775807
            },
            "nonce": {
              "type": "string",
              "minLength": 64,
              "maxLength": 64
            }
          },
          "required": [
            "schema_version",
            "operation_id",
            "effect_kind",
            "authority_scope_digest",
            "operation_seal_digest",
            "deadline_epoch_ms",
            "nonce"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "connection.authorization.oauth.metadata.read.response.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "operation_id": {
              "type": "string",
              "minLength": 36,
              "maxLength": 36
            },
            "outcome": {
              "type": "string",
              "enum": [
                "succeeded",
                "failed_no_effect",
                "action_required",
                "outcome_unknown"
              ]
            },
            "private_result_commitment_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "private_payload_serialized": {
              "type": "boolean",
              "const": false
            }
          },
          "required": [
            "schema_version",
            "operation_id",
            "outcome",
            "private_result_commitment_digest",
            "private_payload_serialized"
          ],
          "additionalProperties": false
        }
      }
    },
    "contract_digest": "sha256:53b9770a699c276036c2f15ea451ec0f10b753dc35452ea6cda48435e2c5719b",
    "semantic_profile_digest": "sha256:fa0f0dc3a3eb8b1737ec2185cc474bd33aa494d9ddd2db11f8cd24e93fe4814a",
    "request_schema_digest": "sha256:268cf1461850d5a3d7d6352f09e6b87ae8981351c698d90631afa1fe51b5f22f",
    "response_schema_digest": "sha256:141a6561642bb7508b28846397d70a01469802a0e73d2cd46d27cd5500f37cd1"
  },
  {
    "steward_plugin_id": "ai.branespace.core.connections",
    "package": {
      "contract_id": "connection.authorization.oauth.browser.launch.v1",
      "capability_name": "connection.authorization.oauth.browser.launch",
      "semantic_profile": {
        "profile_id": "connection.authorization.oauth.browser.launch.semantics.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# connection.authorization.oauth.browser.launch.semantics.v1\n\n- Effect: exactly one sealed browser_launch effect, provided only by the fixed activated ai.branespace.core.connections provider under ADR-160.\n- Authority: dedicated one-shot local-operator initiator under the exact phase-specific consumed approval. Generic invocation and generic payload tracing reject this capability.\n- Custody: request and response contain only operation metadata and commitments. Bounded protocol material crosses nonserializable effect context, sealed transport, and one-use result sink only. No token, state, code, verifier, endpoint body, vault reference, client authentication, or private wrapper is serializable.\n- Protocol: exact prevalidated client registration and pure adapter, Authorization Code plus PKCE S256, one RFC 8707 resource, RFC 9207 response validation according to authenticated server metadata, and distinct strict public network policies. Metadata discovery uses the bounded MCP challenge and RFC 8414/OIDC sequence. Client identity setup has its own reviewed capability. No redirects or automatic replay of an external effect; expanded permissions require fresh consent.\n- Settlement: the sink privately validates one operation-affine result; its exact commitment must match the public response. Provider success cannot publish credentials. The host independently validates custody, eligible candidate fact, lease and pointer CAS; possible unresolved credential mutation remains outcome_unknown without retry."
      },
      "request_schema": {
        "schema_id": "connection.authorization.oauth.browser.launch.request.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "operation_id": {
              "type": "string",
              "minLength": 36,
              "maxLength": 36
            },
            "effect_kind": {
              "type": "string",
              "enum": [
                "browser_launch"
              ]
            },
            "authority_scope_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "operation_seal_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "deadline_epoch_ms": {
              "type": "integer",
              "minimum": 1,
              "maximum": 9223372036854775807
            },
            "nonce": {
              "type": "string",
              "minLength": 64,
              "maxLength": 64
            }
          },
          "required": [
            "schema_version",
            "operation_id",
            "effect_kind",
            "authority_scope_digest",
            "operation_seal_digest",
            "deadline_epoch_ms",
            "nonce"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "connection.authorization.oauth.browser.launch.response.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "operation_id": {
              "type": "string",
              "minLength": 36,
              "maxLength": 36
            },
            "outcome": {
              "type": "string",
              "enum": [
                "succeeded",
                "failed_no_effect",
                "action_required",
                "outcome_unknown"
              ]
            },
            "private_result_commitment_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "private_payload_serialized": {
              "type": "boolean",
              "const": false
            }
          },
          "required": [
            "schema_version",
            "operation_id",
            "outcome",
            "private_result_commitment_digest",
            "private_payload_serialized"
          ],
          "additionalProperties": false
        }
      }
    },
    "contract_digest": "sha256:cb765e31c9480b4741a79bd5f6c0df869cba47ed604f5758ca2497b39d39a709",
    "semantic_profile_digest": "sha256:2a899ed3840750b3df939fbec954560ff1d9360ffec09ea73c3f1843d26da6a3",
    "request_schema_digest": "sha256:d1ab5f861bc501a2ea5ab0366f9e3cd84022b42cbca039d2018789cd93b9f9e6",
    "response_schema_digest": "sha256:1611e687fe616ba20b6add1d44c499d59aa4c7f58b86e71f86b25e54b15847fe"
  },
  {
    "steward_plugin_id": "ai.branespace.core.connections",
    "package": {
      "contract_id": "connection.authorization.oauth.code.exchange.v1",
      "capability_name": "connection.authorization.oauth.code.exchange",
      "semantic_profile": {
        "profile_id": "connection.authorization.oauth.code.exchange.semantics.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# connection.authorization.oauth.code.exchange.semantics.v1\n\n- Effect: exactly one sealed code_exchange effect, provided only by the fixed activated ai.branespace.core.connections provider under ADR-160.\n- Authority: dedicated one-shot local-operator initiator under the exact phase-specific consumed approval. Generic invocation and generic payload tracing reject this capability.\n- Custody: request and response contain only operation metadata and commitments. Bounded protocol material crosses nonserializable effect context, sealed transport, and one-use result sink only. No token, state, code, verifier, endpoint body, vault reference, client authentication, or private wrapper is serializable.\n- Protocol: exact prevalidated client registration and pure adapter, Authorization Code plus PKCE S256, one RFC 8707 resource, RFC 9207 response validation according to authenticated server metadata, and distinct strict public network policies. Metadata discovery uses the bounded MCP challenge and RFC 8414/OIDC sequence. Client identity setup has its own reviewed capability. No redirects or automatic replay of an external effect; expanded permissions require fresh consent.\n- Settlement: the sink privately validates one operation-affine result; its exact commitment must match the public response. Provider success cannot publish credentials. The host independently validates custody, eligible candidate fact, lease and pointer CAS; possible unresolved credential mutation remains outcome_unknown without retry."
      },
      "request_schema": {
        "schema_id": "connection.authorization.oauth.code.exchange.request.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "operation_id": {
              "type": "string",
              "minLength": 36,
              "maxLength": 36
            },
            "effect_kind": {
              "type": "string",
              "enum": [
                "code_exchange"
              ]
            },
            "authority_scope_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "operation_seal_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "deadline_epoch_ms": {
              "type": "integer",
              "minimum": 1,
              "maximum": 9223372036854775807
            },
            "nonce": {
              "type": "string",
              "minLength": 64,
              "maxLength": 64
            }
          },
          "required": [
            "schema_version",
            "operation_id",
            "effect_kind",
            "authority_scope_digest",
            "operation_seal_digest",
            "deadline_epoch_ms",
            "nonce"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "connection.authorization.oauth.code.exchange.response.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "operation_id": {
              "type": "string",
              "minLength": 36,
              "maxLength": 36
            },
            "outcome": {
              "type": "string",
              "enum": [
                "succeeded",
                "failed_no_effect",
                "action_required",
                "outcome_unknown"
              ]
            },
            "private_result_commitment_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "private_payload_serialized": {
              "type": "boolean",
              "const": false
            }
          },
          "required": [
            "schema_version",
            "operation_id",
            "outcome",
            "private_result_commitment_digest",
            "private_payload_serialized"
          ],
          "additionalProperties": false
        }
      }
    },
    "contract_digest": "sha256:094078a26ccbfb578334716c74f080d08b8a1c05bcdf47c0511756ceb0ebe6ee",
    "semantic_profile_digest": "sha256:7e2cd6648773b1e81394b986d6e49b999e3d6951aa22a6e654c8a88a10982f65",
    "request_schema_digest": "sha256:041ba7d4fd0df9b14005e2dfd6a44bcd89e6d1eede235eb814ba70145ccb7083",
    "response_schema_digest": "sha256:9f0b7c910995bb9b15cc4b5bdfea50267c2e9cc681f2214e837bb288625c0b92"
  },
  {
    "steward_plugin_id": "ai.branespace.core.connections",
    "package": {
      "contract_id": "connection.authorization.oauth.token.refresh.v1",
      "capability_name": "connection.authorization.oauth.token.refresh",
      "semantic_profile": {
        "profile_id": "connection.authorization.oauth.token.refresh.semantics.v1",
        "media_type": "text/markdown;charset=utf-8",
        "document": "# connection.authorization.oauth.token.refresh.semantics.v1\n\n- Effect: exactly one sealed refresh effect, provided only by the fixed activated ai.branespace.core.connections provider under ADR-160.\n- Authority: sole manifest-declared ai.branespace.core.connections caller and exact five-field refresh-maintenance grant. Generic invocation and generic payload tracing reject this capability.\n- Custody: request and response contain only operation metadata and commitments. Bounded protocol material crosses nonserializable effect context, sealed transport, and one-use result sink only. No token, state, code, verifier, endpoint body, vault reference, client authentication, or private wrapper is serializable.\n- Protocol: exact prevalidated client registration and pure adapter, Authorization Code plus PKCE S256, one RFC 8707 resource, RFC 9207 response validation according to authenticated server metadata, and distinct strict public network policies. Metadata discovery uses the bounded MCP challenge and RFC 8414/OIDC sequence. Client identity setup has its own reviewed capability. No redirects or automatic replay of an external effect; expanded permissions require fresh consent.\n- Settlement: the sink privately validates one operation-affine result; its exact commitment must match the public response. Provider success cannot publish credentials. The host independently validates custody, eligible candidate fact, lease and pointer CAS; possible unresolved credential mutation remains outcome_unknown without retry."
      },
      "request_schema": {
        "schema_id": "connection.authorization.oauth.token.refresh.request.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "operation_id": {
              "type": "string",
              "minLength": 36,
              "maxLength": 36
            },
            "effect_kind": {
              "type": "string",
              "enum": [
                "refresh"
              ]
            },
            "authority_scope_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "operation_seal_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "deadline_epoch_ms": {
              "type": "integer",
              "minimum": 1,
              "maximum": 9223372036854775807
            },
            "nonce": {
              "type": "string",
              "minLength": 64,
              "maxLength": 64
            }
          },
          "required": [
            "schema_version",
            "operation_id",
            "effect_kind",
            "authority_scope_digest",
            "operation_seal_digest",
            "deadline_epoch_ms",
            "nonce"
          ],
          "additionalProperties": false
        }
      },
      "response_schema": {
        "schema_id": "connection.authorization.oauth.token.refresh.response.v1",
        "schema_language": "branespace.closed_json_schema.v1",
        "schema": {
          "type": "object",
          "properties": {
            "schema_version": {
              "type": "integer",
              "const": 1
            },
            "operation_id": {
              "type": "string",
              "minLength": 36,
              "maxLength": 36
            },
            "outcome": {
              "type": "string",
              "enum": [
                "succeeded",
                "failed_no_effect",
                "action_required",
                "outcome_unknown"
              ]
            },
            "private_result_commitment_digest": {
              "type": "string",
              "minLength": 71,
              "maxLength": 71
            },
            "private_payload_serialized": {
              "type": "boolean",
              "const": false
            }
          },
          "required": [
            "schema_version",
            "operation_id",
            "outcome",
            "private_result_commitment_digest",
            "private_payload_serialized"
          ],
          "additionalProperties": false
        }
      }
    },
    "contract_digest": "sha256:63e2da8156ffa4a2528e44228a6214687076df46d1b8e798ea2cb063b2a08726",
    "semantic_profile_digest": "sha256:19ac54d7a0af36847ecf0e1df023709e33a96d738d131d51c42578806ec0fd4a",
    "request_schema_digest": "sha256:9f433365c080e4d060829fcafe29b62cc01176e7e72c87b958f0800d329a0df8",
    "response_schema_digest": "sha256:458d462d01b3b0a4681f17d6c77f07bec5b81c893a87b0269a8c5adf865e1688"
  }
]
```

## Frozen limits, endpoint encoding, and bearer guard

Every limit is inclusive. A tighter operation/Run/provider/policy deadline wins;
expired or nonpositive remaining time never dispatches. Durable deadlines use
UTC epoch milliseconds with revision fences; process execution uses monotonic
remaining time and cannot extend an expiry after clock rollback.

| Quantity | Maximum |
| --- | ---: |
| One absolute endpoint/resource/issuer URI UTF-8 bytes | 2,048 |
| Public DNS answers in a complete pinned set | 32 |
| Complete public discovery documents / aggregate raw bytes | 8 / 1,048,576 |
| One public metadata document / normalized metadata bytes | 131,072 / 131,072 |
| Authorization-server candidates | 16 |
| One HTTP header block / token response body bytes | 16,384 / 65,536 |
| One typed protected-resource raw response bytes | 1,048,576 |
| Additional public-metadata chunk framing / one chunk-size line bytes | 16,384 / 128 |
| Access token / refresh token / client secret bytes | 8,192 / 8,192 / 8,192 |
| Authorization code bytes / scope tokens / one scope-token bytes | 8,192 / 512 / 128 |
| Client id bytes / registration records in one options snapshot | 1,024 / 128 |
| Metadata approval / ceremony approval / options lifetime | 120 / 120 / 120 seconds |
| Pending callback lifetime from browser admission | 600 seconds |
| Complete discovery / exchange / refresh operation | 60 / 30 / 30 seconds |
| One DNS / connect+TLS / socket-read attempt | 5 / 10 / 10 seconds |
| Access-token expires_in / proactive refresh skew | 86,400 / 60 seconds |
| Bounded disconnect settlement wait | 30 seconds |

No timeout releases an uncertain writer/use fence. A bounded wait reports
pending/unknown and returns control; it does not overlap credential mutation.
Authorization state and verifier each use 32 random bytes; state is unpadded
base64url (43 ASCII characters), PKCE verifier is the corresponding independent
43-character unpadded base64url value and challenge is unpadded base64url of its
SHA-256, method S256. Presenter/effect nonces are independent 32-byte random
values encoded as 64 lowercase hex characters. Secrets are private values with
repr/serialization denied. Validation errors contain only fixed codes.

Protocol JSON is strict UTF-8, duplicate-key rejecting, bounded before parsing,
and finite-depth (16) and node-count (4,096) constrained. Public canonical values
use unchanged ADR-117 canonical JSON; no float, nonfinite value, surrogate,
normalization, duplicate, or coercion crosses a sealed record. Scopes are unique
ASCII OAuth scope-token values, byte-sorted for commitments, joined with one
space on the wire. Empty scope is an empty set, not a default. Repeated response
scope tokens reject. Expiry is a positive integer; Boolean, fractional, absent,
zero, negative, overflow, or greater than 86,400 is ineligible in this v1 profile.
A ready credential must outlive the exact operation deadline plus refresh skew.

Endpoint canonicalization uses a deliberately strict supported subset:
absolute HTTPS; ASCII DNS host in lowercase A-label form, label lengths 1..63,
total at most 253, no trailing dot, empty label, underscore, whitespace, IP
literal, alternate numeric-IP spelling, userinfo, query delimiter, or fragment
delimiter. Unicode U-label input is rejected rather than mapped under a platform-
dependent IDNA version. Explicit port 443 canonicalizes to omission; other ports
must be canonical decimal 1..65535 without leading zeros. The issuer may retain
an empty path, as may protected resources and data/control endpoints. An empty
HTTP request path is serialized as `/` without changing the resource identity.
Literal non-ASCII path characters reject; Unicode path data must
be percent-encoded strict UTF-8. No NFC/NFKC normalization is applied.

Percent escapes must be complete hex pairs, normalize to uppercase, and decode
unreserved ASCII before commitment. Encoded slash/backslash, percent, NUL,
control/DEL, invalid UTF-8, raw backslash, and dot/dot-dot segments (including
after decoding) reject. Repeated slashes reject. Other reserved characters stay
encoded, with no decode/re-encode through a provider URL library. A resource
matches an endpoint iff canonical origins (scheme, host, effective port) are
identical and paths are equal or the endpoint starts with the resource path
plus one slash (or the resource's existing final slash). `/a` never matches
`/ab`; no query, prefix hostname, or alternate encoding expands a resource.
Issuer comparison retains the validated original string without case folding,
default-port elision or percent normalization, and is never inferred from
endpoint origin. These restrictions are Branespace compatibility limits, not
claims that OAuth forbids other valid URIs.

`oauth_public_strict.v1`, `oauth_protected_resource_strict.v1`, and
`remote_mcp_strict` independently bind the exact target and complete sorted
A/AAAA set. Every address must be public global unicast, excluding private,
loopback, link-local, multicast, unspecified, reserved, IPv4-mapped bypass,
and transition/translation addresses whose embedded target would be excluded.
An empty, oversized, mixed, or changed set rejects. Connect only to a pinned
address from that exact set with the original DNS TLS name, certificate-chain
and hostname validation; never resolve a second time inside the HTTP client.
No redirects, ambient proxies, inherited credentials, TLS disablement, or
fallback resolver/endpoint/protocol exists. Public browser navigation uses the
exact sealed authorization URL; Core's control/data transports retain their
independent policies. Browser redirects at the authorization service remain
that external browser ceremony, not Core transport redirect permission.

The bearer guard scans raw bytes and the exact normalized canonical/text bytes
before either is admitted. Its fixed finite comparisons are the bearer bytes,
standard/URL-safe base64 with and without padding, and lowercase/uppercase hex.
It also checks each of those against one bounded decode of JSON ASCII Unicode
escapes (`\u00HH`), percent byte escapes (`%HH`), or numeric HTML entities
(decimal or hexadecimal), separately; no recursive/composed decoding occurs.
Case-insensitive hex escape parsing admits mixed hex case. The normalized byte
budget is the relevant MCP/typed result budget; raw MCP/catalog wire responses
are at most 1,048,576 bytes. A failed bound/decoding check rejects response
admission without echo. These finite scans cannot detect arbitrary encodings,
fragmentation, encryption, or semantic disclosure and do not establish recipient
confidentiality. The trusted presenter must disclose that recipients receive a
bearer and may return content shown to the user and selected model.

For the finite guard, the original candidate byte sequence is checked before
three independent decoded candidates. Standard and URL-safe base64 are the
usual RFC 4648 byte encodings, both with padding and with trailing padding
removed. Hex wrappers are the lowercase and uppercase ASCII representations.
Exact duplicate patterns may be collapsed. A nonempty private comparison value
contains at most 8,192 bytes. The response limit is supplied only by the trusted
owning contract and is checked before decoding or allocation of variants.
No comparison value, encoded pattern, matched substring, length, or deterministic
secret hash is returned or placed in a diagnostic.

JSON `\u00HH` and percent `%HH` each decode a matching complete escape to one
byte. JSON uses lowercase `u`; hex digits may use either case. Numeric HTML
entities require `&#` followed by decimal digits or `&#x`/`&#X` followed by hex
digits and a final semicolon. Leading zeros are accepted within the input
budget. A complete entity must be a Unicode scalar value (0..10FFFF excluding
surrogates), encoded to UTF-8 without replacement or normalization. Complete
out-of-range numeric entities reject response admission. Other sequences,
including named HTML entities and incomplete/nonmatching escape text, remain
literal for this finite scan; the owning wire parser still independently
validates its input. Each pass reads only original bytes, never another pass's
output, and each decoded candidate must fit the same byte budget. Invalid
types, bounds, or decoding return only `credential_response_unavailable`; any
exact or fixed-wrapper match returns only `credential_reflection_blocked`.
Neither result classifies whether an external effect happened.

The host-only raw admission handle binds the exact operation, source/typed
provider, credential revision, recipient acceptance, raw-response commitment,
and still-held dispatch/use fence. It is nonserializable, one-use, and cannot
be returned as a public package field. Final response admission additionally
commits the normalized digest and all parent currentness, then consumes the raw
handle once. Reflection fencing of the recipient is atomic with rejection;
failed persistence/currentness prevents any release and cannot be healed by a
successful provider result. Admission failure after possible tool dispatch is
still tool-effect uncertainty, never no-effect evidence.

## Frozen bearer guard commitment

The `connection.bearer_response_guard.v1` digest is `sha256:` followed by the
lowercase SHA-256 hex digest of ADR-117 canonical UTF-8 bytes of this exact
preimage. The comparison-policy name denotes the complete finite algorithm
and malformed-input rules above, with no configurable or provider-supplied
variant. This value contains no credential or response derivative.

```json
{
  "protocol": "connection.bearer_response_guard.v1",
  "value": {
    "schema_version": 1,
    "comparison_policy": "exact_fixed_wrappers_independent_single_pass",
    "private_comparison_limit_bytes": 8192,
    "raw_mcp_limit_bytes": 1048576
  }
}
```

## Frozen static MCP bearer admission

For static MCP only, the host computes
`H(agent.tool.mcp_bearer_response_admission.v1, value)` using the existing
ADR-159 domain-separated canonical encoding. `value` has exactly these fields:

```json
[
  "operation_id",
  "source_binding_digest",
  "recipient_confidentiality_acceptance_digest",
  "bearer_response_guard_digest",
  "dispatch_fence_digest",
  "credential_revision",
  "raw_response_digest",
  "normalized_response_digest"
]
```

The operation UUID, source and current recipient acceptance come from the
owning exact MCP context. The guard digest is the fixed host policy above.
The dispatch digest commits that operation's durably acknowledged one-use
marker. `credential_revision` is null: this static-secret path has no OAuth
credential generation, release seal, or credential-use fence. Existing exact
connection/ref binding and revocable operation lifetime remain mandatory.
OAuth uses its separately governed nonnull revision and held credential fence;
it cannot reuse this static admission shape.

The two response digests are `sha256:` plus the lowercase SHA-256 hex digest
of the exact admitted bytes. Each is computed only after its independent
bounded scan succeeds. These host admission digests never hash rejected bytes
or comparison material. The raw response handle is identity-only, nonserializable and bound
to this single owner; a different handle, second raw response, repeated
normalized admission, retained/cross-thread call, or currentness failure
permanently closes the custody. Raw admission alone releases no result.
The host consumes the raw handle once while scanning the normalized bytes,
rechecks parent currentness, and clears private comparison and handle custody
before returning the final digest. The owning operation still revalidates
currentness and commits this digest atomically with its admitted catalog or
known successful tool settlement before any result release.

Reflection calls the exact durable recipient-invalidation path before the
guard returns. A failed invalidation, currentness check or acknowledgement
releases neither response nor admission digest and never permits a retry of
that custody. Private comparison custody is cleared on all terminal paths;
this does not revoke bytes already received by the trusted gateway or remote
recipient and does not classify whether an external effect happened.

## Frozen discovery ceremony records

The discovery-ceremony clarification on 2026-09-08 fixes the existing attempt
and first review as closed metadata records. Their domain-separated digests
use their schema ids, respectively
`connection.authorization.oauth.operation.v1` and
`connection.authorization.oauth.metadata_discovery_approval.v1`, over the
complete record. Operation records are immutable; subsequent stage revisions
do not rewrite reservation intent. Connection ids retain ADR-074's
`conn_` plus 32 lowercase hex encoding. Authorization, operation, approval,
challenge and option/snapshot identities use canonical UUIDs. Revisions,
generations and times are signed-64-bit integers; Boolean coercion rejects.

The first reservation introduces the authorization identity and its exact
connection/profile coordinates from that full operation record. Its
authorization revision is initially zero in `absent`, with generation zero
and no binding. The first consumed discovery approval starts `authorizing`
at the next authorization revision, together with the `discovering` operation
stage in one writer transaction. An introducing reservation cannot replace an
existing authorization identity for the same connection/profile or steal a
held writer; a known settlement leaves the lease generation intact when
emptying it. Every subsequent reservation uses the next generation and the
exact lifecycle predecessor/revision. Unknown settlement retains its owner.

Both authorization and operation branes use the introducing reservation event
as their source (the authorization retains the first reservation across
attempts). The authorization relation has UUIDv5(authorization UUID, relation
type), position 1 role `authorization` targeting that brane, and position 2
role `connection` targeting the exact earlier connection-created event.
Connections are not fabricated as branes. The operation relation has
UUIDv5(operation UUID, relation type), position 1 role `operation` and
position 2 role `authorization`, both brane targets. Relations use schema
version 1, weight 1 and the appropriate introducing event as source.
An approval is a brane of its phase schema, sourced by its first
`approval.transitioned` event; its closed event/record retain the exact
operation and authorization. Repair reconstructs owned branes, relations and
adjacency from these facts, never consent, current eligibility or dispatch.

A prepared review has revision 1. Approve or deny is revision 2; consume
is revision 3 and only follows approval. Expiry/invalidation has revision 2
when prepared, or 3 when already approved. Every transition retains every
parent, option, challenge, rendering, nonce and deadline unchanged; only its
state, revision and the presenter proof introduced by the decision may change.
The CLI branch always has null presenter session and Web-proof digest.
The HTTP branch requires an exact session UUID and proof digest for approve,
deny and all successors of approval. Validating these shapes cannot establish
a trusted presenter; that separate participant must validate the decision.

The adapter choice retains its complete descriptor and independently checked
digest, activated manifest and runtime artifact, and one explicitly selected
option UUID from the host-issued snapshot. Its selection digest is
H(`connection.authorization.oauth.adapter_selection.v1`, complete choice).
Snapshot/presenter commitments live in the containing approval. The descriptor
must exactly match its connection type and fixed authorization profile.
The fixed `connection.authorization.oauth.standard_discovery.v1` rule derives
one protected-resource candidate and one authorization-server candidate;
`maximum_reads=2` for this rule, within the general eight-document ceiling.
The first-phase network identity is `oauth_public_strict.v1`; its digest
must independently match the actual host policy before effect admission.
URI and resource commitments are revalidated from exact local parents; raw
endpoints and remote documents do not enter this review record.

Preparation atomically reserves the writer, records the prepared approval and
advances to `discovery_approval`. A trusted decision changes only the prepared
review. Consumption atomically commits the consumed review, its exact digest
as the stage commitment, and the lifecycle transition; uncertain commit or
readback supplies no dispatch. Historical preparation replay returns metadata
only. Neither read nor replay may reconsume a review or extend its deadline.

Proven pre-exchange cleanup retains one closed reason: `cancelled`, `denied`,
`expired`, `parents_changed`, `discovery_failed` or
`interrupted_before_exchange`. Its absence commitment is
H(`connection.authorization.oauth.pre_exchange_absence.v1`,
`{operation_record_digest, operation_revision, approval_record_digest,
lease_generation, diagnostic_code}`), after any approval invalidation.
This commitment is never evidence by itself: the coordinator must establish
durable credential-dispatch absence. An unknown/unimplemented effect or custody
fact cannot be ignored to manufacture that absence. A consumed review remains
consumed after cleanup. Metadata discovery success alone cannot settle the
whole authorization as succeeded.

The fixture below freezes complete field inventories and independent example
record commitments. The example uses the fixed descriptor above, synthetic
identities and public commitments, and has no live authority.

```json
{
  "operation_fields": [
    "authorization_id",
    "authorization_profile_digest",
    "authorization_profile_id",
    "connection_binding_digest",
    "connection_id",
    "deadline_epoch_ms",
    "expected_authorization_revision",
    "expected_connection_revision",
    "lease_generation",
    "operation_id",
    "operation_kind",
    "owner_digest",
    "predecessor_state",
    "request_commitment_digest",
    "schema_id",
    "schema_version"
  ],
  "approval_fields": [
    "approval_id",
    "authorization_id",
    "challenge_id",
    "deadline_epoch_ms",
    "issued_at_epoch_ms",
    "nonce",
    "operation_id",
    "options_snapshot_digest",
    "options_snapshot_id",
    "parents",
    "phase",
    "presenter_origin",
    "presenter_proof_digest",
    "presenter_session_id",
    "revision",
    "schema_id",
    "schema_version",
    "state",
    "trusted_rendering_digest"
  ],
  "discovery_parent_fields": [
    "adapter_choice",
    "adapter_selection_digest",
    "authorization_profile_digest",
    "authorization_profile_id",
    "authorization_server_candidate_digest",
    "connection_binding_digest",
    "connection_id",
    "connection_revision",
    "connection_type_declaration_digest",
    "connection_type_id",
    "discovery_rules_id",
    "maximum_reads",
    "network_policy_digest",
    "network_policy_id",
    "protected_resource_candidate_digest",
    "protected_resource_digest",
    "registration_id",
    "registration_issuer_digest",
    "registration_record_digest",
    "registration_selection_digest",
    "registration_selection_id",
    "resource_endpoint_binding_digest",
    "resource_indicator_digest"
  ],
  "adapter_choice_fields": [
    "activated_manifest_digest",
    "descriptor_digest",
    "descriptor_record",
    "option_id",
    "runtime_artifact_revision"
  ],
  "approval_event_fields": [
    "approval_id",
    "approval_record",
    "authorization_id",
    "expected_revision",
    "from_state",
    "operation_id",
    "phase",
    "presenter_proof_digest",
    "record_digest",
    "revision",
    "schema_version",
    "subject_id",
    "to_state"
  ],
  "operation_event_fields": {
    "kernel.connection_authorization.oauth.operation.reserved": [
      "authorization_id",
      "connection_id",
      "deadline_epoch_ms",
      "expected_authorization_revision",
      "expected_connection_revision",
      "expected_revision",
      "lease_generation",
      "operation_id",
      "operation_kind",
      "operation_record",
      "owner_digest",
      "predecessor_state",
      "record_digest",
      "request_commitment_digest",
      "revision",
      "schema_version",
      "subject_id"
    ],
    "kernel.connection_authorization.oauth.operation.staged": [
      "authorization_id",
      "expected_revision",
      "from_stage",
      "lease_generation",
      "operation_id",
      "revision",
      "schema_version",
      "stage_commitment_digest",
      "subject_id",
      "to_stage"
    ],
    "kernel.connection_authorization.oauth.operation.settled": [
      "authorization_id",
      "diagnostic_code",
      "expected_revision",
      "lease_generation",
      "operation_id",
      "outcome",
      "revision",
      "schema_version",
      "settlement_evidence_digest",
      "subject_id"
    ]
  },
  "example_operation_digest": "sha256:ab8d033f3261a6843dd67dc2b7b333394997523df2959eb005eabb6505977172",
  "example_prepared_approval_digest": "sha256:e2062714cce011de890d39c000a90bc7cba6bccc2d92a600c3b956d4b583e9be"
}
```

## Frozen terminal discovery review

The terminal-discovery clarification on 2026-09-08 closes the host-created
initial-authorization presenter inputs. It changes neither approval phases nor
effect contracts. The exact inventories below are preimages, not additional
canonical objects or caller-supplied authority.

The 2026-10-08 inventory correction includes the existing operation kind,
predecessor state and proposed authorization generation described below, and
orders the field lists lexically. It introduces no new field semantics.

```json
{
  "options_schema_id": "connection.authorization.oauth.metadata_adapter_options.v1",
  "options_fields": [
    "authorization_generation", "authorization_id", "authorization_profile_digest", "authorization_profile_id",
    "connection_binding_digest", "connection_id", "connection_revision",
    "consumer_binding_digest", "consumer_class",
    "expected_authorization_revision", "expires_at_epoch_ms", "issued_at_epoch_ms",
    "lease_generation", "nonce", "operation_kind", "options", "predecessor_state",
    "presenter_origin", "presenter_session_id",
    "registration_record_digest", "registration_selection_digest",
    "schema_id", "schema_version", "snapshot_id"
  ],
  "rendering_schema_id": "connection.authorization.oauth.metadata_discovery_terminal.v1",
  "rendering_fields": [
    "connection_name", "endpoint_projection", "metadata_urls", "operation_kind", "predecessor_state", "registration_record",
    "resource_endpoint_binding", "resource_indicator", "review", "schema_id", "schema_version"
  ],
  "request_schema_id": "connection.authorization.oauth.connect_request.v1",
  "request_fields": [
    "authorization_id", "expected_authorization_revision", "lease_generation",
    "operation_id", "options_snapshot_digest", "parents", "presenter_origin", "schema_version"
  ],
  "owner_schema_id": "connection.authorization.oauth.coordinator_owner.v1",
  "owner_fields": ["nonce", "operation_id", "owner_id", "schema_version"]
}
```

The options snapshot contains the complete, deterministically adapter-id-sorted
eligible set, with the previously frozen five-field adapter-choice record for
each option. UUID option and snapshot ids and a 32-byte hexadecimal nonce are
fresh for this host presentation. The host bounds the complete snapshot to
64 KiB and never truncates or selects a default, including a sole option.
Only an exact visible `SELECT <option UUID>` chooses; `CANCEL` chooses none.
The snapshot digest is H(options schema id, complete snapshot). Its single
120-second wall-clock deadline and original monotonic cutoff cover selection,
review and discovery. A reconstructed object or a clock rollback cannot extend
them. The presenter branch is `local.cli` with null session and Web proof.
Within that review lifetime, approval consumption starts the existing single
60-second discovery budget. Both metadata requests retain that earlier UTC
deadline and original monotonic cutoff; the second read cannot start another
60-second window. Neither a narrower provider deadline nor a clock rollback
extends the enclosing budget.

The rendering contains the prepared review except `trusted_rendering_digest`,
the source's public name, complete public registration, the three derived
resource/endpoint records, and the two exact deterministic metadata URLs keyed
by `protected_resource` and `authorization_server`. The JSON projection has
sorted keys, ASCII escaping, two-space indentation and no NaN. The fixed host
terminal text states the two one-use HTTPS reads, untrusted metadata, the next
separate browser/credential approval, and the exact `DISCOVER <approval UUID>`
phrase. The trusted rendering commitment is H(rendering schema id,
`{display_text}`) over the complete exact ASCII display, including explanatory
text, newlines and phrase. It contains no own commitment and is recomputed
before publication and every subsequent live use. The structured rendering is
bounded to 64 KiB and its complete display to 128 KiB. The host passes exactly
those bytes to the controlling terminal; stdin, caller booleans and historical
approved records cannot stand in for that decision.

The initial request commitment is H(request schema id, the complete listed
request). `parents` is the already frozen 23-field first-review parent record.
The operation's owner commitment is H(owner schema id, the complete listed
owner preimage), using a fresh host-only owner UUID and 32-byte hexadecimal
nonce. It identifies this coordinator; possessing a digest is not ownership
or a recovery grant. The initial operation deadline is ten minutes from the
options' issue time; the narrower first-review deadline still governs every
metadata read. These encodings contain no approval digest cycle.

Connect accepts the replay-verified `absent` lifecycle with an empty resolved
lease. Explicit Reauthorize accepts the governed replacement predecessors;
it never follows implicitly from a readiness failure. The options and both
trusted renderings disclose `operation_kind` and `predecessor_state`. Options
also contain the proposed `authorization_generation`, one greater than the
maximum generation in canonical custody (zero for an empty inventory). Browser
reservation independently checks and reserves that generation. An attempt
cancelled before pending custody exists does not mint a generation; a reserved
generation is never reused, including after proven deletion. Lease generations
advance independently for every writer. Unknown acknowledgement keeps the old
attempt and supplies no dispatch or automatic retry. The host repeats
source, connection, registration, explicit registration selection, complete
adapter option set, fixed profile, actual network policy and mounted-runtime
joins in the writer before approval consumption and every effect boundary.

Discovery observations remain private until the complete closed candidate
record is admitted in the second reservation, or the later issuer-selection
record is admitted in its owning ceremony. A successful metadata read
trace attests only to that read. It does not publish those records, validate a
credential candidate, authorize browser navigation or make a connection ready.

## Frozen issuer candidate evidence

The 2026-09-08 issuer-evidence amendment closes the existing
`connection.authorization.oauth.authorization_server_candidates.v1` record.
It is an immutable projection introduced inside the second metadata-effect
reservation, not a new authority owner or lifecycle. Its complete field
inventory and inert example commitments are below. Schema version and
observation revision are exactly integer 1: one observation per exact
operation/writer generation, with no replacement or cache revision. Lease
generation remains a positive signed-64-bit writer coordinate, not credential
generation. UUID, digest, fixed-profile and URI encodings remain unchanged.

`protected_resource_metadata_record` is the complete four-field normalized
public-document membrane defined above, including its raw-document digest.
Unknown extensions and raw response bytes never enter this record. The public
projection preserves the original complete issuer array; `authorization_servers`
contains every canonical member in ascending order. Duplicate canonical
identities, omitted members, reordered canonical members and non-arrays are
invalid. The exact registered issuer must occur once. An issuer with no root
path and one with `/` retain their distinct canonical identities. Canonical
resource and issuer commitments use the resource-binding preimages above.

The configured resource determines the sole protected-resource candidate URI.
Its admitted source, complete successful evidence and observation commitment
are represented by the document, first invocation/request and successful trace
joins. No absence or failed first read can introduce this record; the fixed
one-candidate policy permits no unrecorded fallback. The first read's scope
source digest must equal the document's source commitment. The selected issuer
determines the second URI, which must also equal the first review's approved
authorization-server candidate commitment.

The full record digest is H(candidate schema id, complete record). The metadata
digest is the existing public-document digest. The trace digest is H(the
existing trace schema id, complete validated first trace). Its successful
private result commitment must equal H(
`connection.authorization.oauth.effect_result_sink.v1`,
`{request_digest, metadata_role, source_uri, outcome, document_digest}`), with
the exact first request, `metadata_role=protected_resource`, `outcome=found`
and this complete normalized document. Rehashing a substituted document cannot
replace the canonical prior trace. The canonical journal independently checks
the first effect's successful dispatched trace and exact operation, consumed
review, writer and request ancestry; a syntactically valid trace digest alone
is insufficient.

The profile, registration selection/record, adapter selection, policy/rules,
resource indicator and endpoint-binding commitments repeat the consumed first
review. The resource indicator is independently reconstructed from its exact
resource, profile and registration parents. `adapter_currentness_digest` is
H(`connection.authorization.oauth.adapter_currentness.v1`,
`{schema_version: 1, descriptor_digest, activated_manifest_digest,
runtime_artifact_revision}`), using the actual selected choice. It is a
provenance commitment, not proof of live activation. Existing complete local
parent and mounted-runtime checks remain mandatory before each effect.

The candidate record is bounded to 192 KiB: the existing 128 KiB normalized
document, at most sixteen 2048-byte canonical issuer identities, and bounded
parent coordinates. The existing 4096-node and depth-16 limits also apply;
oversize records reject as a whole. The second reservation's 256 KiB bound
includes this record and the existing 16 KiB invocation. Its duplicated digest
must equal both the full record digest and the second scope's candidate
digest. Later dispatch and trace snapshots retain the same immutable candidate
record from this reservation. They do not copy it into trace payloads, whose
`response_data_persisted=false` assertion remains literal. Reopening or
rebuilding the journal neither calls a normalizer nor repeats either read.

```json
{
  "candidate_fields": [
    "adapter_currentness_digest",
    "adapter_selection_digest",
    "authorization_id",
    "authorization_profile_digest",
    "authorization_profile_id",
    "authorization_servers",
    "discovery_approval_digest",
    "discovery_rules_id",
    "lease_generation",
    "metadata_effect_id",
    "metadata_invocation_digest",
    "metadata_request_digest",
    "metadata_result_commitment_digest",
    "metadata_trace_digest",
    "network_policy_digest",
    "network_policy_id",
    "observation_revision",
    "operation_id",
    "protected_resource",
    "protected_resource_digest",
    "protected_resource_metadata_digest",
    "protected_resource_metadata_record",
    "registered_issuer",
    "registration_issuer_digest",
    "registration_record_digest",
    "registration_selection_digest",
    "resource_endpoint_binding_digest",
    "resource_indicator_digest",
    "schema_id",
    "schema_version"
  ],
  "server_scope_fields": [
    "approval_id",
    "approval_record_digest",
    "authorization_id",
    "authorization_server_candidates_digest",
    "discovery_rules_id",
    "lease_generation",
    "maximum_reads",
    "metadata_role",
    "network_policy_digest",
    "network_policy_id",
    "operation_id",
    "protected_resource_metadata_digest",
    "read_number",
    "registration_issuer_digest",
    "source_uri_digest"
  ],
  "server_reservation_fields": [
    "authorization_id",
    "authorization_server_candidates_digest",
    "authorization_server_candidates_record",
    "effect_id",
    "expected_revision",
    "invocation_digest",
    "invocation_record",
    "lease_generation",
    "operation_id",
    "revision",
    "schema_version",
    "subject_id"
  ],
  "candidate_maximum_bytes": 196608,
  "example_candidate_digest": "sha256:345479c874df0b167c63e5f3f618556ea7b01a19c74b02b55bd473a76ce26447",
  "example_server_invocation_digest": "sha256:6046acb4481f1d5bddc5de58af98c184bf7d1c960f14746761e40c81b251f38f",
  "example_server_scope_digest": "sha256:bbab9e8e9b3ca8ea3693049b7b86d96e72b4d00d275670d90e5f9295fc10a39e",
  "example_server_seal_digest": "sha256:d73a6b8ed4510358e977ff2106acceee5403ef2c0991e57adb2f021a205c1d8b"
}
```

## Frozen issuer selection proof

The issuer proof uses `connection.authorization.oauth.issuer_selection.v1`
and the complete field inventory below. Schema version and proof revision are
exactly integer 1. The operation, authorization, writer, profile, registration,
adapter, resource, policy and resource-binding parents equal the canonical
candidate record. `issuer` equals its exact `registered_issuer` and its issuer
commitment. The full proof digest is H(proof schema id, complete proof).
`audience_mechanism` is `rfc8707_single_resource` and
`issuer_response_validation` is `rfc9207_required`.

The authorization-server metadata record is the full closed four-field public
projection, preserving the source-document digest and all normalized supported
fields. Its URI equals the deterministic candidate for that issuer. The
metadata effect/invocation/request/trace/result fields refer to the successful
second read, whose scope seals the complete canonical first-read candidate
record. Both metadata digests retain their existing document encoding. The
trace and private result commitment use the same formulas as candidate evidence,
now with `metadata_role=authorization_server`. The exact selected registration
and complete server document must pass the standard compatibility rules above.
An unknown extension or raw response body cannot enter this proof.

The host issues the proof only after successful canonical second-read trace
and independent normalization, within the original discovery window. Its issue
time is no earlier than the first review's issue time and strictly before the
second invocation deadline. Expiry is exactly the lesser of issue time plus
120,000 milliseconds and the immutable operation deadline. The live coordinator
retains a monotonic cutoff captured before construction; slow construction
spends that budget. Issuing another timestamp from old evidence cannot bypass
the original discovery cutoff or the second review's one-use phase rules.

The proof is bounded to 160 KiB, including the existing 128 KiB normalized
document and bounded parents; the existing node/depth limits also apply.
Historical construction and parent validation never read a clock or grant
authority. The separate admission-window predicate rejects before issue time
and at or after expiry; live second-approval consumption also requires the
original monotonic window, actual local parents and the trusted decision.
The prepared second approval must introduce this complete record and digest
into canonical history. Until that introducing event is acknowledged, the
coordinator holds only a private proposal; the metadata trace does not publish
the proof or authorize a browser or credential operation.

```json
{
  "proof_fields": [
    "adapter_currentness_digest",
    "adapter_selection_digest",
    "audience_mechanism",
    "authorization_id",
    "authorization_profile_digest",
    "authorization_profile_id",
    "authorization_server_candidates_digest",
    "authorization_server_metadata_digest",
    "authorization_server_metadata_record",
    "authorization_server_metadata_uri",
    "discovery_rules_id",
    "expires_at_epoch_ms",
    "issued_at_epoch_ms",
    "issuer",
    "issuer_response_validation",
    "lease_generation",
    "metadata_effect_id",
    "metadata_invocation_digest",
    "metadata_request_digest",
    "metadata_result_commitment_digest",
    "metadata_trace_digest",
    "network_policy_digest",
    "network_policy_id",
    "operation_id",
    "proof_revision",
    "protected_resource",
    "protected_resource_digest",
    "protected_resource_metadata_digest",
    "registration_issuer_digest",
    "registration_record_digest",
    "registration_selection_digest",
    "resource_endpoint_binding_digest",
    "resource_indicator_digest",
    "schema_id",
    "schema_version"
  ],
  "proof_maximum_bytes": 163840,
  "example_proof_digest": "sha256:012dcccad9c083e14b1a106f2ccda2ff913161e5126a10b0e93cc3f6e3837acd"
}
```

## Frozen public metadata network policy

The concrete discovery-policy commitment fixes the existing
`oauth_public_strict.v1` value below. Its digest is H(policy id, complete value).
This is a fixed description of the implemented host transport and public-address
classifier, not ordinary configuration, a selectable policy, a destination proof,
or a capability grant. Numeric limits in the host reader are taken from this
immutable value. The other fields describe the fixed wire/TLS/parser behavior;
they do not enable switches or alternate transports. Its `header_rules` value
governs admitted fields. The 2026-11-30 amendment discards unused fields
after syntax validation and before that rule. The classifier still
requires the standard library's global classification and rejects reserved,
multicast, unspecified, loopback, link-local and scoped addresses, in addition
to the explicit excluded networks and IPv6 restriction below.

The first review and every derived metadata scope must equal this exact current
policy id and digest. A correctly shaped arbitrary hash does not admit an
operation. Changed policy requires a new review; a stale scope cannot replace
its hash or reuse a dispatch marker. DNS observations, selected numeric address
and TLS identity still require independent live validation by the sealed reader.
No network policy value authorizes remote metadata to choose a client or issuer.
This fingerprint does not change the independent MCP data-plane policy.

```json
{
  "policy": {
    "schema_version": 1,
    "address_rules": {
      "classifier": "python_ipaddress_global_nonreserved",
      "reject_flags": [
        "is_reserved",
        "is_multicast",
        "is_unspecified",
        "is_loopback",
        "is_link_local"
      ],
      "reject_scoped_ipv6": true,
      "allowed_ipv6_network": "2000::/3",
      "denied_networks": [
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "168.63.129.16/32",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "3fff::/20"
      ]
    },
    "maximum_dns_answers": 32,
    "maximum_outstanding_resolvers": 4,
    "dns_deadline_ms": 5000,
    "connect_tls_deadline_ms": 10000,
    "io_deadline_ms": 10000,
    "operation_deadline_ms": 60000,
    "maximum_document_bytes": 131072,
    "maximum_header_bytes": 16384,
    "maximum_chunk_framing_bytes": 16384,
    "maximum_chunk_size_line_bytes": 128,
    "receive_chunk_bytes": 8192,
    "dns_rechecks": [
      "before_connect",
      "before_result_release"
    ],
    "address_choice": "first_sorted_only",
    "tls_minimum": "1.2",
    "tls_identity": "native_ca_and_exact_hostname",
    "tls_alpn": "http/1.1",
    "allow_no_alpn": true,
    "tls_key_logging": false,
    "method": "GET",
    "http_versions": [
      "HTTP/1.0",
      "HTTP/1.1"
    ],
    "request_headers": {
      "Accept": "application/json",
      "Accept-Encoding": "identity",
      "Connection": "close",
      "Host": "exact_canonical_authority"
    },
    "response_statuses": [
      200,
      404
    ],
    "success_content_type": "application/json",
    "accepted_charset": "utf-8",
    "response_framing": [
      "content_length",
      "chunked_without_extensions_or_trailers",
      "connection_close"
    ],
    "header_rules": "ascii_no_folding_duplicates_only_for_www_authenticate",
    "redirects": false,
    "retries": false,
    "ambient_proxy": false,
    "ambient_credentials": false,
    "cookie_jar": false,
    "discovery": "mcp_2026_07_28_bounded_challenge_rfc8414_oidc"
  },
  "digest": "sha256:ffaf9d5ef9d74be28ad1592c90e5fb3137520387f3651d3a2796c0e85f2033cc"
}
```

## Frozen metadata effect journal

The effect-journal clarification on 2026-09-08 closes the metadata variant of
the existing dedicated invocation, scope, seal and trace. These bounded records
grant no authority by parsing. Admission joins the current consumed discovery
review, exact operation revision and writer generation, trusted command origin,
current parents, and the fixed activated provider/package through registry and
kernel policy. The dedicated direct-operator policy has no plugin caller,
generic grant, or low-risk fallback. The host supplies the fixed rule; request
data cannot lower the registered risk or substitute a provider.

The invocation schema is `connection.authorization.oauth.effect_invocation.v1`.
Its metadata variant has exactly: `schema_id`, `schema_version`, `effect_id`,
`operation_id`, `authorization_id`, `operation_revision`, `lease_generation`,
`initiator`, `capability_name`, `provider_id`, `provider_plugin_id`,
`activated_manifest_digest`, `runtime_artifact_revision`,
`contract_steward_plugin_id`, `contract_id`, `contract_digest`, `risk_class`,
`authority_scope_schema_id`, `authority_scope`, `authority_scope_digest`,
`operation_seal_schema_id`, `operation_seal_digest`, `deadline_epoch_ms`, `nonce`.
Schema version is integer 1. The initiator has exactly `schema_id` fixed to
`connection.authorization.oauth.initiator.v1`, `actor_id=local.node.operator`
and `origin=local.cli | local.http`; origin must equal the consumed review's
presenter origin. Provider/package/risk coordinates equal the fixed metadata
package above. UUIDs, signed-64-bit positive integers and digests retain the
encodings above. Nonce is 64 lowercase hexadecimal characters. Record size is
at most 16 KiB. The deadline is no later than its operation/review, and admission
requires at most 60 seconds remaining. The request's operation id continues to
identify its parent authorization operation; a fresh effect UUID distinguishes
each individual read without changing the seven-field public package.

The scope schema is `connection.authorization.oauth.metadata.scope.v1`. Its
protected-resource variant has exactly `operation_id`, `authorization_id`, `lease_generation`,
`approval_id`, `approval_record_digest`, `metadata_role`, `read_number`,
`source_uri_digest`, `network_policy_id`, `network_policy_digest`,
`discovery_rules_id`, `maximum_reads`. The authorization-server variant adds
exactly `protected_resource_metadata_digest`,
`authorization_server_candidates_digest` and `registration_issuer_digest`.
These equal the complete candidate record introduced by that reservation.
Roles are `protected_resource` at read 1
and `authorization_server` at read 2; maximum reads is exactly integer 2.
Rule/policy ids retain the first review's fixed ids. The source commitment is
H(`connection.authorization.oauth.metadata_source.v1`,
`{metadata_role, source_uri}`), using the exact canonical deterministic HTTPS
candidate. It equals that role's candidate commitment in the consumed review.
All shared coordinates equal that review and its immutable attempt. Scope
digest uses the existing scoped-permission encoding, not H(protocol,value).

The seal schema is `connection.authorization.oauth.metadata.operation_seal.v1`.
Its digest is H(seal schema id, invocation with exactly `schema_id`,
`schema_version`, `authority_scope`, `operation_seal_schema_id` and
`operation_seal_digest` removed). Thus it includes the scope digest, exact
provider/artifact/package, initiator, effect and operation identities, writer,
deadline and nonce. The immutable invocation digest is H(invocation schema id,
complete invocation). Its public request is deterministically reconstructed
from version 1, parent operation id, `effect_kind=metadata`, scope/seal digests,
deadline and nonce; a separate mutable request record is unnecessary.

An `effect.reserved` event introduces the full invocation and digest before any
I/O. Its subject is the effect UUID, revision 1/expected 0. An effect is a brane
of the invocation schema, sourced by that event; it has exactly one
`connection.authorization.oauth.effect.operation.v1` relation, identity
UUIDv5(effect UUID, relation type), effect brane role `effect` at position 1 and
operation brane role `operation` at position 2, schema 1/weight 1.
The journal admits at most one reservation for each role of an operation,
including failed or abandoned attempts. Read 2 additionally requires read 1's
successful traced result and current host validation of the complete candidate
set and registration-constrained issuer. A new nonce or effect UUID cannot
retry either role. Repeated reservation inspection never resumes execution.
The second reservation additionally contains `authorization_server_candidates_record`
and its `authorization_server_candidates_digest`. The first reservation has
neither field. The full closed record is defined below and joined to read 1's
successful trace during both live reservation and historical replay. This
bounded 2026-09-08 amendment replaces the earlier identical per-role scope
inventory, which omitted already required observation descendants. An old
prototype second reservation without this evidence is invalid; repair must
not invent it. The second reservation is bounded to 256 KiB; other effect
events retain the 32 KiB bound.

`effect.dispatched` consumes only its exact reserved revision, becoming revision
2, and commits the reconstructed request digest. A successful writer commit and
exact readback must precede DNS, socket creation, or provider transport release.
An uncertain acknowledgement permits no I/O and no repeated dispatch. The
marker conservatively records possible dispatch; it does not assert bytes left.
There is no transition back to reserved and no expiry-based replay.

The terminal trace schema is `connection.authorization.oauth.effect_trace.v1`.
It repeats the invocation's `effect_id`, `operation_id`, `authorization_id`,
`lease_generation`, `initiator`, `capability_name`, `provider_id`,
`provider_plugin_id`, `activated_manifest_digest`, `runtime_artifact_revision`,
`contract_steward_plugin_id`, `contract_id`, `contract_digest`, `risk_class`,
`authority_scope_schema_id`, `authority_scope_digest`, `operation_seal_schema_id`
and `operation_seal_digest`. Its only other fields are `schema_id`,
`schema_version=1`, `invocation_digest`, `dispatch_classification`,
`terminal_state`, `private_result_commitment_digest`, `diagnostic_code`,
`payload_persisted=false`, `response_data_persisted=false`.
Dispatch classification is `not_dispatched` before the marker and
`possibly_dispatched` after it. Terminal state is `succeeded | failed`.
Success requires the dispatch marker, the independently checked private/public
result commitment, and null diagnostic; failure has null result commitment and
one fixed diagnostic: `metadata_transport_unavailable`, `metadata_provider_failed`,
`parents_changed`, `expired` or `interrupted`. No raw response or protocol value
enters the trace. Trace digest is H(trace schema id, complete trace), bounded
to 16 KiB. `effect.traced` is terminal revision 2 from reserved, or 3 from
dispatched. Exact duplicate trace publication returns historical metadata only;
missing/uncertain trace commit never invokes a provider again.

Replay validates complete records, repeated coordinates, exact predecessors,
parent review, operation revision, role budget and dispatch evidence before
repairing projections. Local pre-exchange cleanup may terminate untraced metadata
reservations as `failed/interrupted`, retaining their actual dispatch class.
Authorization `no_effect` here means no credential-changing exchange dispatch;
it never erases metadata network attempts or browser navigation. Unsupported
credential/custody facts still prevent a fabricated absence proof.

The following inert fixture freezes inventories and example commitments:

```json
{
  "invocation_fields": [
    "activated_manifest_digest",
    "authority_scope",
    "authority_scope_digest",
    "authority_scope_schema_id",
    "authorization_id",
    "capability_name",
    "contract_digest",
    "contract_id",
    "contract_steward_plugin_id",
    "deadline_epoch_ms",
    "effect_id",
    "initiator",
    "lease_generation",
    "nonce",
    "operation_id",
    "operation_revision",
    "operation_seal_digest",
    "operation_seal_schema_id",
    "provider_id",
    "provider_plugin_id",
    "risk_class",
    "runtime_artifact_revision",
    "schema_id",
    "schema_version"
  ],
  "scope_fields": [
    "approval_id",
    "approval_record_digest",
    "authorization_id",
    "discovery_rules_id",
    "lease_generation",
    "maximum_reads",
    "metadata_role",
    "network_policy_digest",
    "network_policy_id",
    "operation_id",
    "read_number",
    "source_uri_digest"
  ],
  "trace_fields": [
    "activated_manifest_digest",
    "authority_scope_digest",
    "authority_scope_schema_id",
    "authorization_id",
    "capability_name",
    "contract_digest",
    "contract_id",
    "contract_steward_plugin_id",
    "diagnostic_code",
    "dispatch_classification",
    "effect_id",
    "initiator",
    "invocation_digest",
    "lease_generation",
    "operation_id",
    "operation_seal_digest",
    "operation_seal_schema_id",
    "payload_persisted",
    "private_result_commitment_digest",
    "provider_id",
    "provider_plugin_id",
    "response_data_persisted",
    "risk_class",
    "runtime_artifact_revision",
    "schema_id",
    "schema_version",
    "terminal_state"
  ],
  "event_fields": {
    "kernel.connection_authorization.oauth.effect.reserved": [
      "authorization_id",
      "effect_id",
      "expected_revision",
      "invocation_digest",
      "invocation_record",
      "lease_generation",
      "operation_id",
      "revision",
      "schema_version",
      "subject_id"
    ],
    "kernel.connection_authorization.oauth.effect.dispatched": [
      "authorization_id",
      "effect_id",
      "expected_revision",
      "invocation_digest",
      "lease_generation",
      "operation_id",
      "request_digest",
      "revision",
      "schema_version",
      "subject_id"
    ],
    "kernel.connection_authorization.oauth.effect.traced": [
      "authorization_id",
      "effect_id",
      "expected_revision",
      "lease_generation",
      "operation_id",
      "revision",
      "schema_version",
      "subject_id",
      "trace_record",
      "trace_record_digest"
    ]
  },
  "example_invocation_digest": "sha256:57c05c36f4579666ec04290ad2bf6b63ee2577a563327fd969619a638d5ffef2",
  "example_seal_digest": "sha256:889dd6ad421d78cc229127c5ceb806d8081f18b46b6c34b587a6eac1de6215a1",
  "example_scope_digest": "sha256:4e05731d4eebfaf2d72a5175bff21e2e8298c9820b1830f4a6342eb60018cad4"
}
```

## Frozen browser, callback, and credential publication records

The second review is `connection.authorization.oauth.ceremony_approval.v1`,
with the same closed approval header and transitions as the discovery review,
phase `browser_ceremony`, and maximum canonical size 262,144 bytes. Its parents
contain every discovery-review parent plus exactly `discovery_approval_digest`,
`registration_record`, `issuer_selection_record`, `issuer_selection_digest`,
`network_binding`, `network_binding_digest`, `requested_scopes`, `allow_refresh`,
and `bearer_response_guard_digest`. Fresh reviews also retain
`protected_resource_metadata_record`, `previously_granted_scopes`, and
`scope_request_policy=registration_choice_v1` under the scope-choice amendment
above. Historical records lacking that discriminator retain their original
derivation. The full registration, issuer evidence and
network binding are independently checked against their canonical ancestors.
Requested scopes follow that recorded rule; refresh is a separate Boolean choice
shown in this review. Consumed approval expiry cannot
revoke an already admitted callback, but the pending-attempt deadline and all
current parent/fence checks still apply.

`connection.authorization.oauth.pending_attempt.v1` has exactly:

```json
[
  "schema_id", "schema_version", "operation_id", "authorization_id",
  "lease_generation", "generation", "bundle_revision", "approval_id",
  "approval_record_digest", "network_binding_digest", "resource_indicator_digest",
  "resource_endpoint_binding_digest", "state_digest", "pkce_challenge_digest",
  "authorization_parameters_digest", "issued_at_epoch_ms", "deadline_epoch_ms"
]
```

Its maximum is 8,192 canonical bytes and its deadline is at most 600 seconds
after issuance. State and verifier are independent 32-byte random values,
base64url encoded without padding. Only the state hash and S256 challenge hash
enter the record. The authorization-parameters commitment is
`H(connection.authorization.oauth.authorization_parameters.v1, value)` over
exactly `network_binding_digest`, `approval_record_digest`,
`resource_indicator_digest`, `state_digest`, and `pkce_challenge_digest`.
Second-approval consumption, browser reservation and pending-custody reservation
are atomic. Vault write and readback precede URL release.

`connection.authorization.oauth.callback_admission.v1` is at most 8,192 bytes
and contains exactly `schema_id`, `schema_version`, `operation_id`,
`authorization_id`, `lease_generation`, `pending_record_digest`,
`approval_record_digest`, `network_binding_digest`, `state_digest`,
`issuer_digest`, `callback_digest`, `received_at_epoch_ms`, and `response_kind`.
The final field is `code | error`. Only the host can supply the private receipt
participant; constructing this metadata is not proof that a callback arrived.
The full record and its digest accompany the transition into `exchanging`.

The callback route is exactly `GET /api/v1/oauth/callback` at the registered
`http://127.0.0.1:<configured-core-port>` origin. Duplicate Host headers, other
origins, encoded path aliases, and queries exceeding 65,536 bytes do not reach
the coordinator. It accepts no ordinary Shell bearer in place of issuer/state
validation. All outcomes return the same fixed HTML page with `Cache-Control:
no-store`, `Referrer-Policy: no-referrer`, no cookies or external resources, and
a fixed history replacement to `/api/v1/oauth/complete`. Core access logging is
disabled; the route clears the query from the shared request scope and never
echoes query values or exceptions. The completion route performs no operation.

Browser and code exchange use the closed 24-field effect envelope above.
Their scopes bind the operation/authorization/lease, consumed approval and
pending record, state and parameter commitments, network/resource/registration/
adapter/issuer/discovery evidence, requested-scope and guard digests, and exact
destination/callback digests. Code exchange additionally commits the fixed
token POST policy. Dispatch precedes DNS and reserves one immutable credential
coordinate; a lost reply never authorizes a repeated token request.

`connection.authorization.oauth.credential_bundle_metadata.v1` contains exactly
`schema_id`, `schema_version`, `authorization_id`, `operation_id`, `generation`,
`bundle_revision`, `resource_indicator_digest`, `granted_scopes`,
`refresh_available`, `issued_at_epoch_ms`, and `expires_at_epoch_ms`. Its maximum
is 16,384 bytes. The expiry is derived from a strict integer `expires_in` in
1..86,400 and the conservative dispatch timestamp. This is public metadata,
not a credential hash. The private immutable OS bundle contains the complete
normalized token observation together with this metadata and its digest.

The 32,768-byte `connection.authorization.oauth.credential_candidate.validation.v1`
fact contains exactly `schema_id`, `schema_version`, `authorization_id`,
`operation_id`, `generation`, `bundle_revision`, `candidate_metadata`,
`candidate_metadata_digest`, `operation_record_digest`, `approval_record_digest`,
`pending_record_digest`, `invocation_digest`, `dispatch_commitment_digest`,
`private_result_commitment_digest`, `custody_reservation_digest`,
`expected_authorization_revision`, `expected_credential_revision`,
`lease_generation`, `credential_mutation_fence_revision`, `parent_bindings`,
`observed_at_epoch_ms`, and `currentness_observation_digest`. The currentness
digest is H under that schema id plus `.currentness`, over the complete record
before adding that field. Initial publication expects credential revision 0.
The journal independently joins the actual successful code effect, private
result acknowledgement, written custody, consumed consent and all live parents.

The stable generation binding has exactly `schema_id`, `schema_version`,
`authorization_id`, `generation`, `connection_id`, `authorization_profile_id`,
`protected_resource`, `issuer`, `principal_digest`, `granted_scopes`,
`parent_bindings`, and `ceremony_approval_digest`. An unknown principal is null;
no unvalidated provider identity assertion is substituted. The credential
pointer has exactly `schema_id`, `schema_version`, `authorization_id`,
`generation`, `bundle_revision`, `candidate_metadata_digest`, `binding_digest`,
and `validation_fact_digest`. Binding/pointer publication and custody becoming
current are atomic. Initial `ready` settlement additionally requires proven
pending-bundle deletion. Local recovery can finish an already eligible
publication; it cannot create an eligibility fact or repeat an exchange.

The same-generation refresh variant uses
`connection.authorization.oauth.refresh_candidate.validation.v1`. It retains
the candidate-validation fields above, replaces `pending_record_digest` with
`prior_pointer_digest`, and adds `grant_event_revision` and
`authorization_binding_digest`. Its maximum is 32,768 bytes; its currentness
digest uses this variant's schema id plus `.currentness`. The journal joins
the exact refresh invocation and dispatch, the old pointer, the unchanged
binding, written candidate custody, and the same consumed ceremony approval.
The returned scope set must equal the binding's granted scope set. Neither
subset nor superset produces an eligible refresh validation.

The 16,384-byte maintenance scope contains exactly `authorization_id`,
`generation`, `authorization_binding_digest`, `connection_id`,
`authorization_profile_id`, `granted_scopes`, `ceremony_approval_digest`,
every field of `parent_bindings`, `registration_issuer_digest`,
`protected_resource_digest`, `token_endpoint_digest`, and `token_policy_digest`.
The token-endpoint digest is H under
`connection.authorization.oauth.endpoint.v1` over the complete endpoint record
in the consumed ceremony's network binding. The scope contains no operation
id, deadline, credential revision, or credential reference. Its exact
five-field permission is committed atomically with initial/replacement
publication only when the consumed review permits refresh and the complete
candidate actually contains a refresh credential. A refresh never regrants
that permission; revocation remains effective.

The refresh invocation retains the 24-field effect envelope, replaces
`initiator` with the fixed `caller_plugin_id`, and adds `credential_revision`,
`credential_pointer_digest`, and `grant_event_revision`. Its scope schema is
`connection.authorization.oauth.refresh_maintenance.scope.v1`; its seal schema
is `connection.authorization.oauth.refresh.operation_seal.v1`. The seal hashes
the envelope excluding `schema_id`, `schema_version`, `authority_scope`,
`operation_seal_schema_id`, and `operation_seal_digest`. The trace replaces
the operator initiator with that same fixed caller. Refresh operation,
lifecycle, effect, custody, validation, pointer and settlement events use the
fixed steward as their actor; they do not fabricate an operator ceremony.

The operation's request commitment is H under
`connection.authorization.oauth.refresh_intent.v1` over exactly
`authority_scope`, `credential_pointer_digest`, `credential_revision`, and
`grant_event_revision`. Reservation, its `refreshing` stage, the lifecycle
transition, the one effect reservation, and candidate custody reservation are
atomic. Credential revision uses the new mutation lease generation;
authorization generation stays unchanged. Dispatch and successful evidence
replay join the actual canonical grant prefix, including revoke/regrant
revision changes. Publication emits a new pointer under the existing binding
and atomically marks the old bundle `superseded_unretired` and the candidate
`current`; it emits no new binding fact.

A successful same-scope response may inherit its own generation's refresh
token when the response omits a replacement. A scope change retains complete
candidate custody and settles `action_required`. A possible unresolved token
mutation records `refresh_outcome_unknown` and keeps the old pointer and
exclusive unknown owner. A failure before dispatch may return to `ready`
only after proving the reserved candidate absent and recording its custody as
`proven_deleted`; its diagnostic is `interrupted_before_exchange`. If the prior
credential has expired at the committed settlement timestamp, the no-effect
operation instead settles the lifecycle to `action_required`. Replay derives
the same target from the prior candidate metadata and that canonical timestamp.

The mounted host owns one ephemeral coordinator keyed by connection and
current-pointer digest. Waiters use their own bounded deadline and reread the
canonical result; they receive no cached private response and start no second
request. The durable lease remains the cross-process authority. Catalog, approved
tool and admitted direct typed capability entry points may invoke it before resource-use
reservation, after checking their own grants. Pure historical metadata checks
may inspect a ready or refreshing generation for maintenance without releasing
a credential; effect admission still requires a ready current pointer and a
credential that outlives the actual resource deadline plus the refresh skew.

## Frozen OAuth MCP recipient and resource-use projections

For OAuth, recipient acceptance is a projection of the published authorization
generation's consumed second review. It is separate from the static-MCP
acceptance record and does not grant catalog or tool access. Its schema is
`connection.authorization.oauth.recipient_acceptance.v1`, maximum 8,192 bytes,
with exactly `schema_id`, `schema_version`, `authorization_id`, `revision`
(the authorization generation), `authorization_binding_digest`,
`ceremony_approval_digest`, `source_binding_digest`,
`resource_endpoint_binding_digest`, `bearer_response_guard_digest`, and
`trusted_rendering_digest`. The source binding is taken from the exact
registration selection committed by that review. No independent consent table
or copied browser state is introduced.

The existing catalog/tool reservation and dispatch journals, and the direct
typed capability trace below, own credential-use
lifetime. For a catalog reservation, remove `credential_fences`; for a tool
reservation, remove `oauth_fences`. The use-fence preimage is exactly
`operation_kind` (`catalog | tool | capability`), that complete remaining `operation`,
`authorization_binding_digest`, `credential_pointer_digest`, and
`credential_mutation_fence_revision`. Hash it under
`connection.authorization.oauth.credential_use_fence.v1`. The release-seal
digest is H under
`connection.authorization.oauth.access_token_release.operation_seal.v1`, over
exactly `credential_use_fence_digest` and `credential_pointer_digest`.
The reservation's existing three-field fence object retains those two digests
and the positive `credential_revision` from the pointer's bundle revision.
The final resource marker rechecks these values against the current pointer in
its writer transaction. An acknowledged marker activates the use fence; expiry
alone never releases it. A catalog observation or known tool settlement proves
completion. Under the 2026-09-11 catalog terminal-rejection amendment, an
ordinary canonical catalog rejection also releases credential use: the host
must close the operation context and its bearer custody before publishing that
rejection. This is local request completion, never evidence of no network
request or external effect. The existing rejected outcome, dispatch fact,
diagnostic, and command key remain unchanged, including on historical replay.
No retry or refresh occurs merely because rejection is recorded.

Catalog admission precedes any proactive refresh. That refresh keeps its own
bounded mutation deadline. After it settles, Core revalidates the reviewed
authority and issues the catalog operation with its separate 60-second
deadline; it never extends a previously issued catalog record or dispatch.

A dispatched catalog with no terminal fact remains held regardless of elapsed
time or process restart. A `credential_reflection_blocked` rejection still
retains its independent recipient fence until explicit replacement; it cannot
be repaired by same-generation refresh. An OAuth MCP tool invocation lacking
known settlement and exact closure evidence likewise remains held for explicit
recovery/replacement. Other unknown resource-use rules remain unchanged.

### Independent OAuth MCP tool custody closure amendment (2026-09-16)

The existing invocation brane may receive one independent host-owned
`kernel.agent_tool.invocation.custody_closed` event, with source
`kernel.agent_tools` and actor `local.node.operator`. This is not a tool
observation or settlement. It applies only to an acknowledged OAuth MCP tool
dispatch with no settlement; direct typed capabilities and catalog operations
retain their existing rules.

The closed envelope contains exactly integer `schema_version=1`, `invocation_id`,
`authorization_binding_digest`, `receipt_record`, and `receipt_digest`. The
receipt contains exactly `schema_id`
(`connection.authorization.oauth.tool_custody_closure.v1`), integer
`schema_version=1`, `invocation_id`, `authorization_binding_digest`,
`credential_revision`, `credential_use_fence_digest`, `dispatch_fence_digest`,
and `closure_method` (`provider_call_ended | owner_reconciled`). The receipt is
bounded to 4,096 bytes and its digest is H under that schema over the complete
receipt; the envelope is bounded to 8,192 bytes. All original coordinates are
recomputed from the canonical reservation and dispatch. Existing resource
commitments and use-fence derivation remain unchanged.

For `provider_call_ended`, the synchronous trusted gateway must actually have
returned or unwound through transport cleanup, and the host must revoke its
operation-affine protected context before recording closure. Closing a flag,
requesting cancellation, reaching a deadline or recording an unknown Turn while
the provider call may still run is insufficient. This local cleanup does not
require termination of the entire Run or worker after an already completed
synchronous call. For `owner_reconciled`, the explicit recovery proof below is
required instead. Neither method can be supplied as authority by caller or
provider JSON: a private host proof callback must validate the exact current
operation. The receipt contains no credentials, arguments, responses or exception
prose, and does not claim revocation of an arbitrarily copied bearer.

The closure writer requires the expected canonical dispatch and exact owner
proof in its active transaction. Refresh, reauthorization and disconnect consume
only a unique, valid closure joined to that same operation/revision in their
existing serialized fence checks. Inconsistent identity, conflicting duplicates,
malformed history, stale proof or unproved cleanup fails closed. Repeating the
same proven local closure is idempotent; it performs no network request or
credential release. Closure of one operation cannot release a concurrent use or
another credential revision. No second mutable use-lease registry is introduced.

Explicit recovery of an orphan requires proved quiescence of its actual recorded
owner generation, including effect-capable descendants, and exclusion of future
use by that owner during the local write. Live sealed callback/termination
custody or a cooperating ownership guard may supply proof only for the exact
operation they actually covered. A guard first created after a legacy dispatch,
a missing in-memory owner, generation change, restart or elapsed time does not
retroactively prove closure. A legacy stopped-owner transition must establish
that exact termination and exclusion through supported local evidence before
writing; if it cannot, the orphan remains held with the missing evidence
inspectable. Operator intent alone does not manufacture this proof.

The external effect remains unknown and the original dispatch, missing or
unknown settlement, and quarantined Job/Run/Move remain unchanged. This receipt
neither starts a new Run nor resumes or retries the old operation. Later
independently admitted work performs all current grant, connection, recipient,
provider and credential checks. Credential reflection independently retains its
recipient fence until explicit replacement, even if local custody is closed.
Unknown token exchange or refresh mutation is outside this resource-use rule
and retains the existing credential-writer reconciliation restrictions.

### Direct typed capability dispatch clarification (2026-09-09)

An ordinary typed OAuth call retains its ordinary capability caller, provider,
package validation and permission admission. It selects only the explicitly
configured default of the compatibility facet's exact connection type; it
never chooses another ready connection. Agent-use approval is additional only
when an Agent invokes the tool. The direct call creates no Job, Run, Move or
second credential-use lease. Legacy provider contexts remain unchanged.
An exact, nonserializable prepared-invocation admission is consumed before
maintenance. Copies, duplicate calls and concurrent claimants cannot renew it
or start another refresh, context or resource request.

Its reservation, dispatch and settlement are successive closed version-3
records in the existing `kernel.capability.invocation.traced` event family and
source. Versions 1 and 2 retain their encodings. The Core-connections contract
owns this OAuth-specific variant outside the kernel. The record carries the
ordinary trace fields plus `protected_resource_invocation`, containing exactly
`reservation`, `dispatch` and `settlement`. Each event repeats the complete
immutable reservation and acknowledged prior stage; replay checks the prefix.
The ordinary invocation id is the sole operation identity. The actor is the
ordinary caller. No request or response payload is persisted.

The reservation contains exactly `invocation_id`, `deadline_epoch_ms`,
`consumer_binding` (the existing closed typed consumer), `authority_scope`
(the exact typed authorization commitments), `request_digest` (SHA-256 of the
validated canonical request), and `oauth_fences`. Its deadline is at most 60
seconds after admission and must precede token expiry by the existing skew.
Its fence preimage uses `operation_kind=capability` and removes `oauth_fences`.
The dispatch contains exactly `protected_resource_dispatch` (the same closed
record used by the typed Agent lane) and `dispatch_fence_digest`, hashing the
complete reservation and that record under
`connection.authorization.oauth.direct_dispatch_fence.v1`.

Settlement contains exactly `state`, `diagnostic_code`, and
`response_admission_digest`. State is `succeeded`, `provider_failed`,
`response_invalid`, or `outcome_unknown`. Success requires acknowledged
dispatch and the matching host response-admission digest. An exception or
invalid response after dispatch remains unknown; no retry or elapsed deadline
turns it into proof of no effect. A guarded response rejection stores only
`credential_reflection_blocked`, invalidates that exact recipient through the
same canonical trace, and remains unknown. Explicit replacement may supersede
that completed host rejection; other unresolved dispatches keep their use
fence. Nonterminal trace states are `reserved` and `dispatch_started`.
Generic tracing reads back this terminal fact rather than appending a second
ungoverned result. Currentness is checked at reservation, dispatch, token
release, raw admission and normalized admission; settlement readback precedes
ordinary caller disclosure.

### Operation-owned observations and fixed transitions (2026-10-31)

The host operation may retain detached raw facts under ADR-175's exact owner,
store/history, artifact, full-selector and protected-dependency rules. Each
authority boundary acquires one fresh complete coherent observation, including
changed payload, and reevaluates local policy, clock and operation state. A cheap
checkpoint followed by independently current getters is not one observation.
This grants no cached permission decision, transferable permit, secret retention
in shared facts, or plugin access to database handles or host transactions.

The observation is current at its actual statement/snapshot visibility cut.
It cannot extend an older MVCC snapshot by calling its last SELECT fresh.
Nested checks may share it only in the same bounded host continuation without
provider reentry, waiting, another external operation, expiry, owner closure or
relevant mutation. A revocation visible at acquisition withholds the next action
or release; a revocation racing after that cut cannot be promised to recall
already-authorized I/O. No database lease or exclusion spans network or vault work.

Reacquisition updates evidence, not sealed source/default/registration/generation/
recipient/invocation expectations. Only an independently acknowledged owned
transition may advance its corresponding expected state under the existing rule.
Ordinary grants retain ADR-010 current policy; refresh's pinned maintenance-grant
revision remains pinned. The existing disconnect-after-dispatch exception is
limited to that exact held credential use and does not exempt ordinary revocation.

For a direct typed protected-resource invocation, retain the public preparation
observation and this closed authority schedule. Each row establishes fresh facts;
“reuse” below means nested checks within that same host continuation only.

| Boundary | Fresh observation owner | Permitted nested reuse |
| --- | --- | --- |
| Reservation and provider-context entry | Reservation writer, then exact independent committed acknowledgement with current authority | Context construction and immediate host setup |
| Public endpoint property | Public property admission | Local immutable projection checks |
| Public marker entry before preparation DNS | Marker admission | Immediately nested transport preparation |
| After preparation DNS and dispatch marker | Dispatch writer, then exact independent acknowledgement with current authority | Post-DNS and post-marker checks |
| Transport entry before DNS recheck | Transport entry admission | Immediately nested pre-DNS check |
| After DNS before TLS | Post-DNS admission | Exact address consumption |
| After TLS before final DNS recheck | Post-TLS admission | Local pin/lifetime checks |
| After final DNS before vault access | Pre-vault admission | Transport, context, bearer and vault-entry validation |
| After vault access before token release | Post-vault admission | Vault-exit and bearer-custody validation |
| Immediately before authenticated send | Pre-send admission | Bounded request construction without provider reentry |
| After response before raw bytes return | Receive admission | Private receive/reflection checks |
| Public raw-response admission | Public response admission | Exact raw-response identity checks |
| After provider parsing before successful disclosure | Success writer validates fresh facts and normalized admission, then independent committed acknowledgement | Pure bounded validation and journal checks |

Public prepare, endpoint and raw-response admissions remain distinct because
caller/provider code may execute between them. The public token accessor grants
no authority usable after returning to provider code. Agent/MCP owners retain
their additional approval, dispatch, normalization and disclosure authority;
the direct schedule cannot substitute for those gates.

Refresh retains its own preview, old-token vault, token-transport and candidate-
vault boundaries, its maintenance grant, and five separately meaningful commits:
reservation, dispatch, result trace, candidate custody/validation, and publication/
settlement. Candidate eligibility remains independently durable before publication.
Direct reservation, dispatch and settlement retain their three commits. Neither
statement batching nor projection coalescing removes canonical events or changes
intermediate reducer invariants, exact sequence/CAS or recovery outcomes.

A closed refresh writer may replace its independent precommit confirmation with
one independent postcommit acknowledgement only after the adapter proves fresh
complete authority under existing writer/maintenance exclusion, fixed transition
validation without arbitrary application/provider callbacks, and the original
rollback-sensitive native mutation/transaction witness through completion. If
that proof does not hold, precommit confirmation remains. Generic callback-bearing
phases keep their existing confirmation contract. Acknowledgement validates the
exact expected receipt, not any newer record, and may acquire current authority
in the same coherent read. Committed receipt and current policy are separate:
revocation after a proven commit withholds further action, but does not make the
write aborted. An unknown commit retires its writer; missing acknowledgement
never permits automatic retry or proves abort.

Normalized response preparation may produce bounded canonical bytes and a pure
comparison result before the settlement writer. The host holds these in exact,
nonserializable, operation-affine custody; the result is not response admission.
Fresh settlement facts validate the original raw handle, recipient, dispatch and
normalized commitment before consuming final admission. A successful closed
command records that admission with settlement. Reflection selects the existing
rejection/recipient-invalidation command and preserves `outcome_unknown` after
possible dispatch. The pure scanner cannot invoke the old invalidation callback
inside another writer. Public guard return and disclosure still require the
governed durable invalidation or successful admission and its acknowledgement;
failed persistence releases neither bytes nor a usable digest. No new wrapper,
public token API, repair path or cross-plugin transaction is introduced.

For typed OAuth invocations only, the existing tool dispatch event additionally
retains `protected_resource_dispatch`. The closed record has `schema_id`
(`connection.authorization.oauth.protected_resource_dispatch.v1`), integer
`schema_version=1`, and seven digests: `target_digest`,
`request_commitment_digest`, `approved_address_binding_digest`,
`compatibility_digest`, `network_policy_digest`, `bearer_response_guard_digest`,
and `recipient_confidentiality_acceptance_digest`. The last four equal the
reserved typed OAuth approval's exact compatibility, policy, guard and recipient
commitments. The host verifies the first three against its current request and
opaque address before the marker CAS. The complete record enters the existing
dispatch-fence preimage, so replay validates the exact metadata without storing
the target, headers, body, bearer or private address object. Other invocation
classes omit this field and keep their existing event encoding. The record
alone grants neither dispatch nor credential access.

Typed response custody uses
`connection.authorization.oauth.typed_bearer_response_admission.v1` over the
OAuth MCP admission fields below plus `protected_resource_dispatch_digest`
(H of the closed dispatch record under its schema id). Its final
`access_token_release_seal_digest` is H under the existing release-seal schema
over `{base_access_token_release_seal_digest, protected_resource_dispatch_digest,
dispatch_fence_digest}`. This binds the reserved credential pointer to the
acknowledged exact typed resource marker; MCP and typed admissions cannot
substitute for each other. Both use the same host raw/normalized guard and
recipient invalidation rules.

OAuth MCP response admission uses the separate protocol
`connection.authorization.oauth.mcp_bearer_response_admission.v1`. Its preimage
has the eight fields listed for static MCP admission, a nonnull credential
revision, and the additional `credential_use_fence_digest` and
`access_token_release_seal_digest`. The same host guard scans raw and normalized
bytes, but static and OAuth accessors and commitment shapes cannot substitute
for one another. Reflection rejection invalidates the exact generation's
recipient projection from the canonical resource receipt, leaves OAuth
lifecycle truth unchanged, and requires the full new authorization ceremony.

Every credential-changing writer checks the resource journals in the same
transaction that reserves its lease. An explicit Reauthorize command can
supersede a finished host rejection: a canonical rejected catalog operation,
or the exact tool recipient-rejection receipt below. Independently, the exact
OAuth MCP custody-closure receipt above may release an ordinary use fence.
Neither path can supersede a live resource dispatch without its required proof.
The original rejected or unknown resource outcome remains unchanged and is
never replayed. The new generation's approval, publication and new grants
replace its authority.

For an OAuth tool invocation whose external outcome remains unknown, the host
records its response rejection using the existing
`kernel.agent_tool.recipient_acceptance.invalidated` event family and
`kernel.agent_tools` source. The exact OAuth payload variant is
`schema_version`, `invocation_id`, `authorization_binding_digest`,
`receipt_record`, and `receipt_digest`. The receipt contains exactly
`schema_id` (`connection.authorization.oauth.recipient_rejection.v1`),
`schema_version`, `invocation_id`, `authorization_binding_digest`,
`recipient_confidentiality_acceptance_digest`, `dispatch_fence_digest`, and
`diagnostic_code` (`credential_reflection_blocked`), bounded to 4,096 bytes.
Its digest is H under that receipt schema over the complete receipt. The host
requires its operation-affine guard's actual rejection and joins the canonical
unsettled dispatch, approval and generation before writing; independent
post-commit readback must reproduce the same receipt. This fact invalidates
recipient eligibility without creating a tool observation or settlement.

Reauthorization publication uses the same eligible-candidate, binding and
pointer schemas. Validation records the actual prior credential revision.
Binding and pointer events each advance their own canonical publication
revision and retain their exact prior digest; these revisions are independent
of authorization and lease generations. Publication atomically marks the old
current bundle `superseded_unretired` under the new operation's lease, with the
new pointer digest as evidence, and the new bundle current. Historical custody
and quarantine remain. Cancellation restores the exact prior lifecycle and
pointer. A replacement of `outcome_unknown` retains that state and an unresolved
lease on cancellation or known scope failure; only proven new publication
restores ready. The previous terminal operation is never rewritten.

## Frozen durable records, events, and replay

Canonical source is `kernel.connection_authorizations.oauth`. Every metadata
event has schema_version=1, its exact subject UUID, positive revision, and
expected_revision (0 only for a new subject, otherwise its predecessor).
Unknown fields reject. The existing event envelope supplies event identity,
source, timestamp, and actor; these are not duplicated as loose
payload. Record digests use ADR-117 canonical bytes and domain-separated
H(protocol,value) as defined by the owning record identity, excluding only its
own digest. Durable authority scopes retain the existing scoped-permission
encoding, as specified in ADR-159's exact companion; the scope schema id is a
separate coordinate in the grant key. Inventory coordinates are safe identity components; their derived
vault key is never an event, setting, public DTO, log, or general SecretRef.

One connection has at most one live authorization identity per exact profile;
authorization generation is monotone and never reused. Each operation brane
has exactly one immutable `connection.authorization.oauth.operation.authorization.v1`
relation to its authorization; the authorization has exactly one immutable
`connection.authorization.oauth.connection.v1` relation to its connection.
A custom operator registration has one immutable
`connection.authorization.oauth.client_registration.source.v1` relation to
its source brane. Plugin declarations instead have the exact closed release/
manifest provenance and no fictitious brane relation. Historical generations,
registrations, and operations remain related and inspectable.

The following names extend prefix `kernel.connection_authorization.oauth.`.
All rows carry the base revision envelope above; listed fields are the complete
additional payload except that the authorization-server `effect.reserved`
variant also carries `authorization_server_candidates_record` and
`authorization_server_candidates_digest`, as closed above.
Record/digest fields reference validated closed metadata
records described in the contract rules, never unvalidated dictionaries.

Replay-record clarification, 2026-09-08: an introducing event carries the full
closed metadata record alongside its digest. Admission and replay independently
validate the record, recompute its domain-separated digest, and require every
repeated event coordinate to equal the record coordinate. A digest-only event,
missing record, mismatched record, or record with an unknown field rejects;
replay must not consult a mutable cache to recover omitted canonical metadata.
Later events may refer to an already introduced record by its exact digest.
These records contain only the metadata allowed by their respective contracts,
never raw remote documents, authorization parameters, codes, state, verifiers,
credentials, credential derivatives, vault addresses, or secret references.

| Event suffix | Additional fields | Exact admission / replay rule |
| --- | --- | --- |
| client_registration.published | registration_id, slot_digest, registration_record, record_digest, expected_catalog_current, supersedes_registration_id_and_digest | one publication replaces exact current slot in one event; null predecessor iff empty |
| client_registration.retired | registration_id, slot_digest, record_digest | exact current slot only; no replacement and no cross-slot target |
| client_registration_selection.published | selection_id, slot_digest, selection_record, record_digest, expected_slot_revision, supersedes_selection_id_and_digest | fresh immutable UUID; full closed record; exact predecessor and next slot revision; trusted presenter and current option/parents required at admission |
| client_registration_selection.cleared | selection_id, slot_digest, record_digest, expected_slot_revision | exact current record only; preserves history and increments the slot revision even when emptied |
| operation.reserved | operation_id, authorization_id, connection_id, operation_kind, predecessor_state, expected_connection_revision, expected_authorization_revision, lease_generation, owner_digest, request_commitment_digest, deadline_epoch_ms, operation_record, record_digest | full immutable attempt includes exact connection binding and profile; kinds authorize, reauthorize, refresh, reconcile, disconnect; one writer lease, retain exact predecessor/quarantine |
| operation.staged | operation_id, authorization_id, from_stage, to_stage, lease_generation, stage_commitment_digest | exact closed stage predecessor and matching lease |
| approval.transitioned | approval_id, operation_id, authorization_id, phase, from_state, to_state, approval_record, record_digest, presenter_proof_digest | phases metadata_discovery or browser_ceremony; separate prepared/approved/consumed graph; CLI proof null only for validated controlling-terminal branch |
| lifecycle.transitioned | authorization_id, operation_id, from_state, to_state, binding_digest, generation, diagnostic_code | exact graph below; host evidence, never provider state claim |
| custody.reserved | authorization_id, operation_id, generation, bundle_kind, bundle_revision, lease_generation | pending or credential; unique coordinate, intent before any vault write |
| custody.observed | authorization_id, operation_id, generation, bundle_kind, bundle_revision, from_status, to_status, evidence_digest | exact custody graph and OS-vault evidence; missing is not proved deleted |
| credential_candidate.validated | authorization_id, operation_id, generation, bundle_revision, validation_fact, validation_fact_digest, lease_generation | complete eligible validation under exact original parents; reconciliation cannot create it |
| binding.published | authorization_id, operation_id, generation, binding_record, binding_digest, validation_fact_digest, prior_binding_digest | eligible exchange, monotone new generation, exact writer/connection/registration/parent CAS |
| credential_pointer.published | authorization_id, operation_id, generation, bundle_revision, pointer_record, pointer_digest, prior_pointer_digest, validation_fact_digest, lease_generation | eligible complete bundle, no held use fence, original parent CAS; atomic pointer and publication event |
| credential_use.reserved | authorization_id, operation_id, generation, bundle_revision, use_fence_digest, owner_digest | one exact protected operation; writer cannot advance pointer while held |
| credential_use.released | authorization_id, operation_id, generation, bundle_revision, use_fence_digest, settlement_evidence_digest | exact holder and proven settlement or explicit local reconciliation; no guessed expiry release |
| quarantine.recorded | authorization_id, operation_id, generation, bundle_kind, bundle_revision, diagnostic_code | retain every possibly written/ineligible/unsettled candidate across generations |
| effect.reserved | effect_id, operation_id, authorization_id, lease_generation, invocation_record, invocation_digest | fresh effect UUID and full immutable invocation; one role/attempt; exact consumed review and live writer |
| effect.dispatched | effect_id, operation_id, authorization_id, lease_generation, invocation_digest, request_digest | exact reserved revision only; acknowledged commit before any DNS or bytes; uncertain acknowledgement never retries |
| effect.traced | effect_id, operation_id, authorization_id, lease_generation, trace_record, trace_record_digest | exact closed effect_trace record and predecessor, payload_persisted=false and response_data_persisted=false; trace loss never repeats effect |
| operation.settled | operation_id, authorization_id, outcome, diagnostic_code, settlement_evidence_digest, lease_generation | known no-effect/success/action-required/unknown; unknown preserves unresolved lease and custody fences |
| disconnect.requested | authorization_id, operation_id, connection_id, expected_authorization_revision, requested_at_epoch_ms | operator request brane fences new admission before waiting for a live owner; one active request per authorization |
| disconnect.retired | authorization_id, operation_id, request_digest, custody_inventory_digest, binding_digest, pointer_digest, expected_binding_revision, binding_revision, expected_pointer_revision, pointer_revision, lease_generation | exact new disconnect lease; atomic projection retraction and pending retirement of the whole inventory |
| disconnect.proven | authorization_id, operation_id, request_digest, custody_inventory_digest, deletion_evidence_digest, lease_generation | fenced use/writers and proved deletion of every inventory coordinate across every generation |

One writer reservation and one compatible resource-use reservation cannot both
win their original conflicting revision. A use reservation that wins retains
its exact credential through settlement; a refresh lease that wins blocks old
contexts. Source/connection disable/update/delete advance the same authorization
currentness fence and block new use. A write lease has no timeout-stealing rule.
A returned deadline failure may be terminal for presentation but never silently
releases unknown custody or overlaps another token request.

Closed operation stages are reserved, discovery_approval, discovering,
ceremony_approval, pending_callback, exchanging, refreshing, reconciling,
disconnecting, and settled. Authorize/reauthorize follow the two approval stages
in order; exchange cannot precede exact callback admission. Refresh follows
reserved->refreshing; reconcile follows reserved->reconciling; disconnect follows
reserved->disconnecting. Every branch reaches settled only with the independently
proved outcome, keeping unresolved custody fences when unknown. Cancellation
from any stage before exchange dispatch is a known no-effect settlement only
when durable dispatch absence is proved; later cancellation records uncertainty.
No stage is a reentrant permission to repeat an effect.

Custody statuses are reserved, written, current, superseded_unretired,
quarantined, deletion_pending, proven_deleted. A reserve precedes the write;
written follows exact vault write/presence evidence. Only eligible validated
publication moves written to current while its prior current becomes
superseded_unretired in the same transaction. Any unresolved candidate may
become quarantined. Explicit cleanup moves reserved/written/superseded_unretired/
quarantined to deletion_pending; current may do so only after fencing all use
under explicit disconnect. Proven deletion requires exact OS-vault deletion
and absence evidence. There is no transition out of proven_deleted and no
coordinate reuse. Pending bundles are retired by the same inventory protocol.
Uncertain vault write stays reserved/quarantined, never presumed absent.

The authorization transition graph is closed:

- An approved user replacement from absent/ready/action_required/disconnected/
  revoked/outcome_unknown may enter authorizing while retaining the predecessor.
- Authorizing returns to its exact predecessor on cancellation, expiry, or
  proven no-effect failure; a non-unknown predecessor may instead become
  action_required when independently proved necessary. It reaches ready only
  on eligible new-generation publication, preserving earlier quarantines.
- Ready enters refreshing only under the host refresh lease. Exact successful
  publication returns ready without changing binding identity. Proven no-effect
  failure returns ready only if the old credential still revalidates; otherwise
  action_required. Complete ineligible scope change quarantines and requires
  action; unprovable dispatched settlement enters outcome_unknown.
- A possibly dispatched credential mutation without settlement enters
  outcome_unknown. Reconciliation may leave it only through an already-proved
  exact publication or eligible local CAS under the original validation fact.
  Explicit replacement may leave it only after a new admitted generation commits.
- Provider-proven revocation alone reaches revoked; generic invalid_grant is
  action_required only with no uncertain mutation, otherwise outcome_unknown.
- Explicit disconnect reaches disconnected only with the disconnect.proven
  fact over complete custody. Any unsupported transition or stale CAS rejects.

Neither a changed scope set nor a missing refresh token from exchange can be
repaired with predecessor material. Refresh token omission may inherit only
the same exact authorization generation and unchanged complete bindings.
Refresh scope omission inherits the exact previous set; explicit returned scope
must equal it. Exchange scopes are response scope or approved scope, must stay
inside the registration ceiling, and must stay within a named ceremony's
approved request. Protected-resource readiness and dispatch accept an eligible
subset under its actual binding. Independent capability grants remain required.
Unknown predecessor replacement retains unknown for any incomplete/ineligible
new exchange until new-generation publication is proved. A reconciliation
operation cannot upgrade, regenerate, or invent a candidate-validation fact.

## Protocol sources and deliberate restrictions

The single-resource requirement is Branespace's narrower profile of
[RFC 8707](https://www.rfc-editor.org/info/rfc8707/). Issuer response validation
use [RFC 9207](https://www.rfc-editor.org/info/rfc9207/). Protected-resource
metadata discovery follows [RFC 9728](https://www.rfc-editor.org/info/rfc9728/),
retaining complete candidates before local deterministic issuer selection.
These references describe wire standards; they do not override this profile's
separate authority, custody, endpoint, approval, and recovery restrictions.

## Frozen conformance vectors

These values contain synthetic protocol fixtures only. Rejected callbacks must
not consume a valid pending state or dispatch exchange. Forbidden recovery
operations preserve the original uncertainty and custody evidence.

```json
{
  "canonical_endpoints": [
    {
      "input": "https://EXAMPLE.COM:443/mcp/%7euser",
      "canonical": "https://example.com/mcp/~user"
    },
    {
      "input": "https://xn--bcher-kva.example/a/%c3%a9",
      "canonical": "https://xn--bcher-kva.example/a/%C3%A9"
    }
  ],
  "rejected_endpoints": [
    "http://example.com/mcp",
    "https://127.0.0.1/mcp",
    "https://[::1]/mcp",
    "https://user@example.com/mcp",
    "https://example.com/mcp?",
    "https://example.com/mcp#",
    "https://example.com/a/%2fadmin",
    "https://example.com/a/%2e%2e/b",
    "https://example.com/a/%252e",
    "https://example.com/a//b",
    "https://bücher.example/mcp",
    "https://example.com/é"
  ],
  "resource_matches": [
    {
      "resource": "https://example.com/a",
      "endpoint": "https://example.com/a/b",
      "match": true
    },
    {
      "resource": "https://example.com/a/",
      "endpoint": "https://example.com/a/b",
      "match": true
    },
    {
      "resource": "https://example.com/a",
      "endpoint": "https://example.com/ab",
      "match": false
    },
    {
      "resource": "https://example.com/a",
      "endpoint": "https://example.com:8443/a",
      "match": false
    }
  ],
  "pkce": {
    "verifier": "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
    "challenge": "6oZqdX5MOLq_qBJ8vppAnT4fk6AP8UiP9zX8-Rev_9A",
    "method": "S256"
  },
  "callback_rejections": [
    "missing_iss",
    "duplicate_iss",
    "wrong_iss_on_success",
    "wrong_iss_on_error",
    "duplicate_state",
    "expired_pending",
    "already_consumed",
    "code_and_error",
    "connection_drift",
    "lease_drift"
  ],
  "forbidden_recovery": [
    "repeat_dispatched_exchange",
    "reactive_refresh_after_401",
    "publish_without_validation_fact",
    "scope_subset_refresh_as_ready",
    "inherit_refresh_token_on_exchange",
    "timeout_steal_unknown_lease",
    "disconnect_with_unproved_deletion",
    "clear_predecessor_unknown_on_cancel"
  ],
  "race_outcomes": [
    {
      "winner": "credential_use",
      "loser": "refresh_pointer_publication",
      "token_released_to_original_operation": true
    },
    {
      "winner": "refresh_lease",
      "loser": "stale_protected_context",
      "token_released_to_original_operation": false
    }
  ],
  "credential_response": [
    {
      "private": "synthetic-test-key",
      "response": "prefix:synthetic-test-key:suffix",
      "outcome": "credential_reflection_blocked"
    },
    {
      "private": "synthetic-test-key",
      "response": "c3ludGhldGljLXRlc3Qta2V5",
      "outcome": "credential_reflection_blocked"
    },
    {
      "private": "synthetic-test-key",
      "response": "%37%33%37%39%36%65%37%34%36%38%36%35%37%34%36%39%36%33%32%64%37%34%36%35%37%33%37%34%32%64%36%62%36%35%37%39",
      "outcome": "credential_reflection_blocked"
    },
    {
      "private": "synthetic-test-key",
      "response": "\\u0073\\u0079\\u006E\\u0074\\u0068\\u0065\\u0074\\u0069\\u0063\\u002D\\u0074\\u0065\\u0073\\u0074\\u002D\\u006B\\u0065\\u0079",
      "outcome": "credential_reflection_blocked"
    },
    {
      "private": "é😀",
      "response": "&#233;&#X1F600;",
      "outcome": "credential_reflection_blocked"
    },
    {
      "private": "synthetic-test-key",
      "response": "&#x110000;",
      "outcome": "credential_response_unavailable"
    },
    {
      "private": "synthetic-test-key",
      "response": "a bounded ordinary response",
      "outcome": "clear"
    },
    {
      "private": "synthetic-test-key",
      "response": "%2573%2579%256e%2574%2568%2565%2574%2569%2563%252d%2574%2565%2573%2574%252d%256b%2565%2579",
      "outcome": "clear"
    }
  ]
}
```


### Reviewed Public-Client URL Onboarding (2026-09-11)

The standards amendment supersedes the earlier single-GET, pre-registration-only,
mandatory-wire-issuer and fixed-default-scope restrictions. The profile label
`rfc9207_required` means mandatory RFC 9207 validation according to authenticated
server metadata. The `default` scope policy now means the reviewed standard scope
selection described above; neither label grants permissions without fresh consent.

The fixed critical `connection.authorization.oauth.client.setup.v1` capability
precedes account sign-in. Its event-backed setup brane retains source/connection
ancestry, runtime and profile coordinates, public discovery evidence, selected
issuer/client method/scopes, signed reviews, ordered dispatch facts and outcome.
Raw response bodies, credentials, authorization codes and callback state are not
serialized in these facts. Each network step revalidates its live source, runtime,
exclusive writer, consumed approval and registered one-shot policy before I/O.

The initial signed review authorizes finite public discovery. A fixed unauthenticated
`tools/list` POST to the saved MCP endpoint may return a Bearer challenge. Its
`resource_metadata` URL has priority; otherwise resource-path and root well-known
GETs are tried in order. Only a 404 advances a fallback. For an issuer with a path,
RFC 8414 metadata is followed by OIDC well-known path insertion and OIDC suffix
locations; a root issuer has two distinct candidates. Metadata must bind the
saved resource and the selected exact issuer. Malformed, conflicting or wrong-issuer
200 responses stop discovery. No redirect, proxy, cookie or ambient credential is
used. Public-address DNS rechecks, TLS identity and existing byte/time bounds apply.
The two logical metadata effects permit at most six wire requests in total; each
winning document preserves the exact URI, ordered attempt/status evidence and only
the whitelisted public challenge fields. Repeated WWW-Authenticate header fields
are combined using HTTP list syntax; ambiguous Bearer challenges reject.

Multiple advertised issuers enter `issuer_selection`; no first-item choice is
made. Metadata then enters `client_configuration`. Existing issuer-bound client
registrations remain preferred. Where advertised, Client ID Metadata Documents
are offered before native public dynamic registration; a supplied public client ID
is also supported. Configuration and issuer choice may be cancelled locally.
A fresh signed `registration_review` confirms the exact selection and callback.
CIMD reads and validates the selected public HTTPS document; DCR sends one reviewed
RFC 7591 POST with native application type, public `none` authentication, code
response, authorization-code grant and refresh grant when advertised. Manual IDs
require no registration POST. Empty scope is omitted from the registration body.
No confidential-client or registration-management secret is retained.

The default CIMD URL is `https://branespace.ai/oauth/client-metadata.json`.
Its client_id must exactly equal that URL and its native redirect metadata must
admit the host-selected loopback callback. Native loopback port variation follows
RFC 8252. This is public app identity, not a callback relay. The provider redirects
the user's browser directly to the local listener; state and PKCE bind that attempt.
Hosting/deploying the document is separate from private local sign-in.

`metadata_review -> reading_metadata -> [issuer_selection -> reading_metadata] ->
client_configuration -> registration_review -> registering` ends in `ready`,
`declined`, `failed_no_effect`, or `outcome_unknown`. Each of the two metadata roles
has one append-only effect; a third effect is either a CIMD GET or a DCR POST.
Only the last dispatched effect can acquire its independently validated result.
A lost DCR response remains uncertain across retries, expiry and restart. No
unresolved registration dispatch is replayed. A missing/invalid CIMD document
reports `client_metadata_unavailable` without creating a client or starting sign-in.

Successful setup and the immutable registration publish atomically through the
existing slot CAS. Explicit Change client setup may replace an existing client or
scope choice after the same reviews; old client IDs are never reused for a new
issuer. Account authorization, PKCE callback, vault storage, token refresh and MCP
capability/consent checks still follow. No same-Run resumption or tool replay occurs.

Proofs bind presenter, host generation, exact record/rendering digests, nonce,
decision, origin and time window through HMAC-SHA256. Historical records retain
canonical bytes. The exact earlier schema pair, four effect contract identities
and two-read budget remain decodable for existing journals; new runtime facets
require current schemas and live dispatch requires the current package/manifest.
Historical decoding cannot renew consent, authorize a fallback or release a token.

### Dynamic client registration adapter binding (2026-11-30)

Client configuration uses the existing 64-option presenter bound for exact current metadata adapters
matching its connection type, declaration and authorization profile. Each option's release digest covers
its adapter ID, descriptor digest, activated manifest digest and runtime artifact revision under
`connection.authorization.oauth.client_setup.adapter.v1`.
A sole match may enter the signed registration review directly. More than one match requires an explicit
selection. A new dynamic selection records the four release fields in `selection.adapter`; the record digest
binds them, and the rendered review includes the adapter ID. Before the registration effect Core runs this
exact adapter on both bounded public discovery documents, verifies the issuer and exact registration endpoint,
and freshly checks the release at dispatch. Missing validation, a changed release or an older review lacking
this selection cannot dispatch. Historic terminal records and the existing effect package retain their identities.

## Frozen reviewed client setup package

The standards amendment updates this package and the four fixed effect semantic declarations together.
The registration transport accepts bounded JSON responses with status 200 or 201;
it sends only the reviewed JSON body and the exact policy headers below.

```json
{
  "provider_id": "ai.branespace.core.connections.oauth_client_setup",
  "contract_digest": "sha256:c35a9a9b97aab8005f40b2eb53cf0b1b4a9f838b8ac021821fd402d51f48ac23",
  "package": {
    "contract_id": "connection.authorization.oauth.client.setup.v1",
    "capability_name": "connection.authorization.oauth.client.setup",
    "semantic_profile": {
      "profile_id": "connection.authorization.oauth.client.setup.semantics.v1",
      "media_type": "text/markdown;charset=utf-8",
      "document": "# OAuth public-client setup\n\nOne fixed first-party provider performs bounded MCP challenge and RFC 8414/OIDC discovery, a public Client ID Metadata Document GET or an RFC 7591 native-client POST for one event-backed setup operation. Two signed operator reviews separately authorize discovery and exact client identity metadata; manual public IDs use no POST. Multiple issuers require an explicit choice and never share client registrations. The one-shot policy, live source/runtime and durable dispatch precede I/O. No generic invocation, credentials, redirects, reactive replay, or private endpoints. Only bounded independently validated public fields leave private response custody. An unresolved registration remains uncertain without automatic retry."
    },
    "request_schema": {
      "schema_id": "connection.authorization.oauth.client.setup.request.v1",
      "schema_language": "branespace.closed_json_schema.v1",
      "schema": {
        "type": "object",
        "properties": {
          "schema_version": {
            "type": "integer",
            "const": 1
          },
          "operation_id": {
            "type": "string",
            "minLength": 36,
            "maxLength": 36
          },
          "effect_kind": {
            "type": "string",
            "enum": [
              "client_setup"
            ]
          },
          "authority_scope_digest": {
            "type": "string",
            "minLength": 71,
            "maxLength": 71
          },
          "operation_seal_digest": {
            "type": "string",
            "minLength": 71,
            "maxLength": 71
          },
          "deadline_epoch_ms": {
            "type": "integer",
            "minimum": 1,
            "maximum": 9223372036854775807
          },
          "nonce": {
            "type": "string",
            "minLength": 64,
            "maxLength": 64
          }
        },
        "required": [
          "schema_version",
          "operation_id",
          "effect_kind",
          "authority_scope_digest",
          "operation_seal_digest",
          "deadline_epoch_ms",
          "nonce"
        ],
        "additionalProperties": false
      }
    },
    "response_schema": {
      "schema_id": "connection.authorization.oauth.client.setup.response.v1",
      "schema_language": "branespace.closed_json_schema.v1",
      "schema": {
        "type": "object",
        "properties": {
          "schema_version": {
            "type": "integer",
            "const": 1
          },
          "operation_id": {
            "type": "string",
            "minLength": 36,
            "maxLength": 36
          },
          "outcome": {
            "type": "string",
            "enum": [
              "succeeded",
              "failed_no_effect",
              "action_required",
              "outcome_unknown"
            ]
          },
          "private_result_commitment_digest": {
            "type": "string",
            "minLength": 71,
            "maxLength": 71
          },
          "private_payload_serialized": {
            "type": "boolean",
            "const": false
          }
        },
        "required": [
          "schema_version",
          "operation_id",
          "outcome",
          "private_result_commitment_digest",
          "private_payload_serialized"
        ],
        "additionalProperties": false
      }
    }
  },
  "registration_network_policy": {
    "schema_version": 1,
    "address_rules": {
      "classifier": "python_ipaddress_global_nonreserved",
      "reject_flags": [
        "is_reserved",
        "is_multicast",
        "is_unspecified",
        "is_loopback",
        "is_link_local"
      ],
      "reject_scoped_ipv6": true,
      "allowed_ipv6_network": "2000::/3",
      "denied_networks": [
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "168.63.129.16/32",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "3fff::/20"
      ]
    },
    "maximum_dns_answers": 32,
    "maximum_outstanding_resolvers": 4,
    "dns_deadline_ms": 5000,
    "connect_tls_deadline_ms": 10000,
    "io_deadline_ms": 10000,
    "operation_deadline_ms": 60000,
    "maximum_document_bytes": 131072,
    "maximum_header_bytes": 16384,
    "maximum_chunk_framing_bytes": 16384,
    "maximum_chunk_size_line_bytes": 128,
    "receive_chunk_bytes": 8192,
    "dns_rechecks": [
      "before_connect",
      "before_result_release"
    ],
    "address_choice": "first_sorted_only",
    "tls_minimum": "1.2",
    "tls_identity": "native_ca_and_exact_hostname",
    "tls_alpn": "http/1.1",
    "allow_no_alpn": true,
    "tls_key_logging": false,
    "method": "POST",
    "http_versions": [
      "HTTP/1.0",
      "HTTP/1.1"
    ],
    "request_headers": {
      "Accept": "application/json",
      "Accept-Encoding": "identity",
      "Connection": "close",
      "Host": "exact_canonical_authority",
      "Content-Type": "application/json",
      "Content-Length": "exact_bounded_json_length"
    },
    "response_statuses": [
      200,
      201,
      400,
      401
    ],
    "success_content_type": "application/json",
    "accepted_charset": "utf-8",
    "response_framing": [
      "content_length",
      "chunked_without_extensions_or_trailers",
      "connection_close"
    ],
    "header_rules": "ascii_no_folding_duplicates_only_for_www_authenticate",
    "redirects": false,
    "retries": false,
    "ambient_proxy": false,
    "ambient_credentials": false,
    "cookie_jar": false,
    "discovery": "mcp_2026_07_28_bounded_challenge_rfc8414_oidc",
    "maximum_request_bytes": 16384
  },
  "registration_network_policy_digest": "sha256:14f0ed9e851786dc7355f6276a9d968960fece2e39168f3477e1dbdedade412f"
}
```
