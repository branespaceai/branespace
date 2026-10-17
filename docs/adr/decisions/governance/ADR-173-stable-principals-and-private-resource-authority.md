# ADR-173: Stable Principals and Private Resource Authority

Date: 2026-10-05

## Status

Accepted

Amended by ADR-172 on 2026-10-17: exact content-free deletion facts may validate
retained scheduled occurrence references. The same deletion transaction pauses
current reuse tasks; no content read, restoration, replay or new effect authority
is granted. Existing private scope, receipt and active-work checks remain.

The owner approved optional identity, private enterprise data and the managed
service direction, then authorized implementation on 2026-10-05. Acceptance
defines the boundary; it is not evidence of implemented isolation or production
eligibility.

Amends: ADR-002, ADR-010, ADR-023, ADR-040, ADR-074, ADR-143

Amended in place on 2026-10-05 with owner approval to preserve bounded private
authority for ADR-143 deletion receipts and cleanup after graph removal.

Amended in place on 2026-10-05 for owner-approved same-deployment restoration:
authority reconfirmation coordinates with ADR-174 custody and ADR-175 lineage.

Amended in place on 2026-10-12 with owner approval for independent ID restoration:
password preservation requires reconciliation with independent current-state
evidence; restored credential state alone cannot renew authentication authority.

Clarified in place on 2026-10-12: reconciliation leaves admission closed for
explicit client repair; separate completion consumes that recovery window.

Amended in place on 2026-10-14 with owner approval for hosted self-service
registration and deployment-owned transactional email. Verified contact claims
remain distinct from principal identity and application authorization.

## Admission Gate

- **Concrete pressure:** independently running teammates need private data in
  one managed Core deployment, while personal SQLite must work without signup.
- **Durability:** principal identity, external bindings and resource ownership
  survive process restarts and changes of authentication provider.
- **Alternatives:** universal local identity cannot distinguish joined users;
  issuer subjects as owner keys couple history to login providers; deferral
  prevents private managed use. Stable Core principals preserve both modes.
- **Novelty:** existing actor text, browser binding and capability grants do not
  identify people or authorize resource reads. This is a separate trust boundary,
  not a new surface for an existing grant.
- **Stability:** ownership does not depend on one issuer, engine, client or UI.
- **Ownership:** Core owns principals and resource authority; trusted identity
  adapters prove external identities; each application owns its own permissions.

## Context

Local command authority proves a trusted composition path, not a portable human
identity. An event's actor records attribution, not ownership. Sharing a database
must not expose one teammate's records to another or make an online account a
prerequisite for ordinary local use.

## Decision

### Stable internal identity, optional external identity

Every new personal Core home automatically creates a stable opaque principal
and a distinct private security space. Creation is offline, requires no account
registration and does not start or contact ID. Bundled default SQLite remains a
complete independent mode. Use globally unique portable identities rather than
universal `1`; physical internal keys may differ.

Principals, security spaces and meaningful membership/ownership facts use
branes, typed relations and canonical events. Their normalized current-state
projections are updated atomically with those facts. Local bootstrap is
idempotent and preserves the same principal and space across restart. It does
not rewrite historical event actors. Security space is an authority scope,
not the Shell's disposable visual workspace.

Trusted local composition resolves the home principal through its local binding.
Existing `local.node.operator` attribution, browser/device binding and runtime
generation remain distinct from that principal. Caller-supplied actor fields,
headers, IDs or a local HTTP bearer cannot choose or prove another principal.
Creating a principal alone establishes no multi-user isolation claim.

External authentication is optional. An admitted binding uses the exact trusted
issuer and case-sensitive subject together, within its configured work context.
Issuer/subject equality follows the verified protocol, never database-default
case folding. Email, public name, GitHub username and matching subjects from
different issuers are not linking evidence. Pairwise subjects may differ between
relying clients; Core and Registry must not infer one global subject from them.

Linking or replacing a binding requires explicit authority and proof of the
affected identities. Principal identity, resource ownership and historical
attribution survive the approved change. Unlinking or deleting an external
account does not cascade-delete Core resources. Personal and company identities
never merge implicitly. Linking does not upload personal data or change storage.

### Authentication and resource authorization are separate

An explicitly enabled hosted ID deployment may admit self-service email/password
registration. It requires email verification before ordinary sign-in, library-owned
verification and recovery tokens, bounded abuse controls, and a configured mail
transport. Registration, resend and recovery responses do not disclose account
existence. Private deployments may retain operator enrollment and use their own
mail infrastructure; neither account creation nor mail delivery contacts the
public service implicitly. Better Auth retains credential and token ownership.

Email delivery is an external effect owned by the sending application. Only
bounded application templates and admitted recipients reach the configured
transport. Mail acceptance is not proof of inbox delivery; uncertain sends are
not automatically replayed. Tokens remain confined to their authentication
purpose and protected mail, never logs or ordinary delivery receipts. Explicit
OIDC email consent may disclose a verified contact address to a relying app for
notifications, but matching that address does not link identities or grant roles.

Hosted braneID, self-hosted braneID and an enterprise OIDC issuer are external
identity authorities. Core need not run our ID service to use enterprise OIDC.
Trust is configured for the selected work context by an authorized administrator;
plugins, agents and first-login claims cannot enroll issuers or grant roles.

Relying applications verify issuer, audience, purpose, protocol replay defenses
and finite configured freshness through established protocol implementations.
ID tokens identify login and are not arbitrary API access tokens. Each
application has its own appropriately scoped session and authorization state.
Native clients use an external browser and authorization code with PKCE, without
a distributed confidential client secret. Invalid or unavailable required proof
fails closed; trusted LAN location is not authentication or TLS policy.

Issuer disablement, application membership revocation and resource grants have
distinct freshness semantics. A deployment must declare and enforce supported
token/key/session bounds before admitting the managed profile; no implicit
unbounded offline authorization or immediate disconnected revocation is promised.
Core resource and membership authority is checked at the authorization points
governed by ADR-174. Previously authorized bytes or effects may arrive later.

A protected aggregate records its security space and authority owner. Actor,
creator, owner, calling plugin and executing node remain separate identities.
Children may inherit authority through a checked parent; duplicate scope columns
must not permit a conflicting parent/child scope. Ownership changes append
canonical facts rather than rewriting historical actors.

The initial managed profile is private. Deployment membership permits use of
the service, not access to another user's conversations, objects or agent state.
No collaborative conversation, shared Agent or ambient team-wide read grant is
introduced. Future sharing requires explicit resource authority under this same
boundary. Missing scope is not permission to read legacy or foreign data.

Access checks precede direct-ID reads, lists/counts, relationship traversal,
events, search, indexes, caches, streams, objects, exports and model-context
assembly. Scope must constrain data before disclosure to another principal or
provider. Cached revisions and unguessable IDs are not authorization. A resource
owner still needs existing capability, consent, credential and egress authority
for effects. A capability grant does not itself grant resource access.

ADR-143 permanent deletion removes the live ownership projection and relation.
The content-free canonical deletion fact therefore retains the original ownership
provenance and principal/space scope, with a derived scoped tombstone. This proves
only authority to inspect the exact completed prior-command receipt and reconcile
its pending cleanup after current membership and scope admission. A service-only
restart scan may resume that already-authorized cleanup under current namespace
and canonical deletion custody without current user membership; revocation does
not turn confirmed garbage into a new private-content grant. It cannot restore
content, authorize a new delete key, or replace a live resource ownership check.
The original ownership and deletion events remain canonical; a mutable tombstone
alone is not authority. Independent unresolved effect custody still blocks deletion.

### Administration and separate applications

Deployment administration, security auditing and private-content access are
distinct authority. The administrator is not automatically a conversation
reader. Initial operational audit uses content-free metadata; content auditing
needs a separately admitted policy before it is exposed. Raw DBA access lies
outside application audit guarantees. Infrastructure operators who control
database, server code, trusted plugins, keys or backups remain trusted; this
decision does not claim confidentiality from them.

ID owns accounts, login methods, credentials and signing keys. Core owns resource
authority; Registry owns publishers, memberships and namespace rights. Neither
consumer joins ID's credential tables or copies password/recovery state into
Core events. Each may custody only explicitly issued tokens for its own client
and admitted purpose. Same physical database does not merge these authorities.
Publishing permission is an explicit relationship, not a global user type or an
automatic consequence of GitHub sign-in.

### Authority after recognized restoration

ADR-175's new history preserves stable principals, private ownership and original
attribution. Restored memberships and execution grants are historical evidence,
not current authority. An explicitly authorized operator must reconfirm each
membership and effect grant under the exact current-history transition before use.
An already-active projection or idempotent no-op cannot prove reconfirmation.
Desired plugin and connection configuration does not renew effect authority;
unchanged independent local-origin grants retain their ordinary live checks.

Human API proof must be newly issued beyond the restore's immutable cutover
cutoff, including the declared clock and timestamp-precision allowance. Missing
or unverifiable freshness denies admission; a same-second token is insufficient.
An `iat` claim proves issuance under those bounds, not fresh interactive sign-in.
Refresh, account and signing-key recovery remain the issuer's independent policy.
Current membership and resource checks still apply to every admitted request.

Nodes require explicit enrollment with new-history credentials. Clients make a
new explicit managed-context join; no automatic context rebinding, issuer linking
or transfer of old Resume arms is permitted. Old contexts and attempt custody
remain available for their bounded historical inspection. Prior-history queued
inputs cannot gain dispatch authority by restoring or reenrolling their node.

Core restoration does not restore ID accounts, credentials, keys or sessions,
even in one physical database. A combined database snapshot must not silently
rewind the independently owned ID namespace. Separate issuer restoration needs
its own authority and freshness proof; Core reconfirmation does not supply it.

For recognized same-deployment ID restoration, the ID operator keeps service
admission closed throughout capture, replacement and reconciliation. Preserve
the issuer and stable account/client identifiers. Passwords may survive only
when their credential and account binding match independently retained current
state captured under that closed maintenance boundary, outside the restored
namespace. A backup, restored timestamp, matching email, or Core approval is
not current-state evidence. Changed, absent or unverifiable evidence leaves the
affected account closed pending explicit account recovery; an older password
must not replace a newer one. No automatic provider linking or account merging
is introduced.

Restored sessions, single-use credentials, token records and consent do not
regain authority. Retire restored signing keys before renewed issuance; this
does not recall verification keys or self-contained tokens already cached by
relying applications. Their declared freshness bounds still apply. Reopening
a client requires separate explicit ID-operator approval reconciled with its
current registration, credentials and resource policy; a restored enabled flag
is insufficient. Completion evidence is consumed for that exact recovery and
cannot authorize a later rollback. Failure or interrupted reconciliation keeps
admission closed. Independent current-state custody and writer exclusion are
operator/platform responsibilities, not claims of arbitrary rollback detection.

Reconciliation and completion are distinct: approved client repairs occur only
inside the still-closed recovery window. A repair proves the same client owner,
retains the stable client identity and explicitly approves a supported registration;
it cannot revive a currently revoked client or silently change shared resource
policy. Fresh confidential credentials must have durable operator custody before
client activation. Completion verifies the approved registrations and consumes
the repair window; an uncertain acknowledgement cannot authorize another rotation
or a later recovery. Explicit reopening remains a separate operator action.

This extends ID's existing credential authority, not Core's restore protocol.
Missing-current-state disaster recovery, moving/cloning an issuer and external
enterprise issuer recovery remain outside this first profile. The tradeoff is
retaining unchanged passwords without trusting a stale credential image; account
conflicts and client changes require deliberate recovery instead of silent reuse.

## Precedence

- ADR-002's optional actor remains attribution; canonical principal and
  ownership facts plus their projections are now explicitly admitted.
- ADR-010's capability tuples and lifecycle remain intact, but their effective
  use is additionally bounded by principal/resource authority. They cannot
  authorize cross-principal access merely because plugins match.
- ADR-023's mutation gate remains distinct. Read-only does not exempt a managed
  resource query from authentication and resource authorization.
- ADR-040's local bearer remains non-identifying. Managed person identity is
  separate and cannot be derived by renaming that bearer or trusting an actor ID.
- ADR-074 connections, defaults and secret references are resolved within their
  admitted principal/space/node custody. Co-location grants no credential access;
  no token or signing-key database is made an ordinary Core setting.

- ADR-143 retains only bounded prior deletion authority after graph removal; its
  erasure stop line, exact-receipt idempotency and independent effect custody remain.

## Consequences

Offline personal use and independently administered enterprise identity can
coexist without replacing ownership IDs. Every existing access consumer must
carry its proper scope before managed multi-user use is enabled. This is more
work than adding a user column, but prevents transport authority, attribution and
capability permission from accidentally becoming universal data authority.
