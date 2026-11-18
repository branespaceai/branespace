# ADR-170: Remote Channel Conversation And Approval Authority

Date: 2026-09-25

## Status

Accepted

Accepted by the owner on 2026-09-25, with a request to adopt simpler OpenClaw
interactions where they preserve this boundary. Transport setup and interaction
design do not weaken exact route authority, existing grants or disclosure consent.

Amends: ADR-004, ADR-016, ADR-023, ADR-123, ADR-134, ADR-147, ADR-159

This decision takes precedence only for the explicitly paired channel route and
host-owned remote presenter below. Existing local paths retain their semantics.

Clarified with ADR-023 on 2026-09-27 for inherited origin provenance in bound
internal model operations; outer channel admission and exact grants are unchanged.

Amended with ADR-159 on 2026-09-27 for bounded new-task catalog preflight through
private route-affine custody, preserving its exact saved-lineage and grant joins.
Further amended with ADR-159 on 2026-09-30 and 2026-11-16 with owner approval: fresh catalogs admit new Runs;
selected-definition equality replaces whole-catalog equality to avoid unrelated drift; original Run lifetime remains.

Clarified on 2026-09-28 for single-session transports: a route's sends may use its
live receive session; each send remains one Core-custodied attempt.

Amended in place on 2026-09-28 (owner-approved): transport calls may use the default
connection of the provider plugin's single declared connection type; setup calls
still receive none. Clarified the same day for service-announced connection refresh
and a bounded repeat of an unconfirmed polling read; a further owner-approved amendment
admits signed HTTPS push delivery to a credential-free loopback child listener.

## Context

The standalone iMessage research app demonstrates a direct text channel through
an external `imsg` subprocess. Its fixed command handler, separate receipt
database, browser credential, and simulated job are not Branespace contracts.
The existing Slack plugin is an inert declaration, not a channel runtime.

ADR-023 admits only local CLI and authenticated local HTTP command origins.
ADR-123/147/159 bind interactive approvals to a controlling terminal or an
exact trusted Web presenter. A phone message is neither. Copying a local bearer,
pretending to be a CLI, forwarding browser approval keys, or importing private
agent services from a plugin would bypass those boundaries.

The durable choice is whether a locally paired external conversation may act
as a separately governed user surface, including informed action approval.
That requires new admission and disclosure authority, not just another model
tool or notification destination.

## Admission Gate

- **Concrete pressure:** the owner requires phone-to-agent conversation and
  phone approval without an open Web Shell.
- **Durability:** the choice introduces a remote principal, durable route
  authority, outbound disclosure, and a new approval presenter.
- **Alternatives:** read-only notifications, a bearer bridge, and the explicit
  route boundary below have materially different authority and failure modes.
- **Novelty:** no Accepted channel decision owns this boundary. Narrow edits to
  local HTTP or terminal semantics would misrepresent remote authority.
- **Stability:** the decision is independent of iMessage RPC names, endpoints,
  a particular agent engine, and an implementation sequence.
- **Ownership:** Core owns admission, route authority, canonical facts and
  approval consumption; plugins own transport and native permission mechanics.
  The affected anchors are named in Status. No generic plugin command bus is
  introduced.

## Decision

### One explicit remote route

A local operator pairs one exact external account/conversation/participant
identity to one fresh Core conversation and one exact saved Agent Profile.
The route is a brane with event-backed configuration, revision, authorization,
pause and revocation. The session and transcript retain ADR-134 ownership.
There is no parallel channel conversation store or plugin-owned agent scheduler.

Pairing does not export existing local conversations. Remote requests cannot
enumerate or switch to other conversations, select another Profile, edit grants,
change credentials, install plugins, or mutate the route. Those are local
operator operations. A remotely requested fresh conversation may replace the
route's active session only through its dedicated, revision-fenced operation;
the old session remains inspectable locally.

Local authorization separately identifies: which remote principal may submit
work; the selected Profile and context/model disclosure; which approval details
may leave through this channel; and which final outputs and status notices may
be returned. Native OS permission, plugin activation, possession of the
channel account, and Profile selection do not supply any of these grants.
Existing model, Memory, computer, native-tool and MCP permissions remain live
and conjunctive. Remote approval cannot create or expand them.

A route is inactive by default. Explicit enablement may authorize listening
across Core restarts, subject to exact current plugin/helper/route identity and
live grants. A restart never recreates an old approval, retries a possibly
dispatched operation, or silently adopts changed transport identity.

Clarification (2026-09-27): the trusted local Shell may present these existing
operator ceremonies together in a contract-derived channel module. Provider
native setup stays behind separately registered local-only capabilities; this
does not extend the installed-view bridge or give plugins Core administration.
The reviewed route records its bounded Core execution policy separately from
provider transport settings. That policy retains per-operation approval and
does not create grants. Enabled routes with that policy belong to the Core
process, independently of the module window. Legacy routes without a reviewed
host policy require local setup before managed listening. Core startup accepts
fresh intake only after interrupted-turn recovery; a failed listener requires
an explicit local resume rather than an automatic retry.

### Core-mediated transport and command admission

An activated, verified channel plugin provides closed transport operations for
bounded destination inspection, text reception and text sending. Native setup
operations are distinct, locally requested capabilities. Registration and
application-ready hooks do not start listeners, read an inbox, ask macOS for
permission, or send messages.

Core owns the bounded listener lifetime and supplies revocable, route-affine
custody through a dedicated versioned plugin context. The provider receives no
Core bearer, browser key, generic invoker, database, service locator, or grant
writer. The plugin cannot choose the destination of a host-authored reply.
Stop, disable, release change and shutdown revoke callbacks and fence later
dispatch; an already dispatched external effect is not claimed to be undone.

Clarification (2026-09-28): some transports admit only one live native session
per linked account device, so a separate helper per send would displace the
listener. Such a provider may deliver each Core-admitted send through that exact
route's live receive session. The send contract's dedicated helper means custody
the send call itself starts. No send custody outlives the listener, a send
without the exact live session dispatches nothing, and each call stays one attempt
whose uncertainty remains `outcome_unknown`. No queue, reconnect or retry follows,
and the v1 contract texts and digests are unchanged.

Amendment (2026-09-28): transport calls previously had no connection authority, so
a service needing bearer tokens would push credentials into plugin-held storage.
Inspection, receive and send may now resolve only the default connection of the
provider plugin's own single declared connection type, through ADR-074's existing
connection and secret-reference lifecycle within the invocation's operation scope.
Zero or several declared types bind nothing, another plugin's type is refused,
setup capabilities still receive no credentials, and route settings stay
credential-free.

Clarification (2026-09-28): when the messaging service announces that it will close
a connection for a refresh, the transport may open a replacement for the same
verified application and account before the old one closes. Intake continues
without replay or backfill; an unannounced loss still ends intake without restart.

Clarification (2026-09-28): a polling transport's service holds each update until
a later read confirms it. Such a transport may repeat a failed read of the same
unconfirmed position at most three times within seconds; this neither skips nor
replays input and reconnects nothing. A refusal, a competing reader, revoked
credentials or persistent failure still ends intake without restart.

Amendment (2026-09-28, owner-approved): some services deliver messages only by HTTPS
push to a public endpoint. For them, inspection and receive may run a listener bound
to loopback in a child process holding no Core authority or connection secret,
reached through a tunnel the operator runs; anyone reaching it is untrusted. It
exists only within that call, reads no body before the service's signed token
verifies against published keys, issuer, audience, validity and bound endpoint, and
refuses all else. Inspection may await one such message to learn a conversation.

Trusted host composition derives a distinct `remote.channel` origin and remote
actor from the admitted route. Only dedicated session submission, exact-session
status, cancellation and exact pending-approval commands admit it. Plugin data
cannot select a command origin or an arbitrary Core command. Kernel values
remain transport-neutral because this is a shared security boundary, not an
iMessage implementation in Core.

For model operations bound to an admitted Run, ADR-023's internal-origin
clarification applies: the host retains remote provenance without repeating
surface admission inside model helpers. The Run's exact route authority and
each child model's grants remain live requirements. A remote origin label alone
cannot authorize a call or impersonate a local command.

The 2026-09-27 remote preflight amendment allows host composition to refresh
catalog readiness only for a fresh ordinary task message admitted by the exact
live route, using that route's unchanged saved Profile. After current admission
validation and duplicate lookup, but before Profile preparation and durable
session-turn claim, private route-affine custody may authorize the existing
bounded catalog operation. Existing canonical operation journals and a stable
command key suppress duplicate dispatch; no separate durable preflight object
or generic remote catalog command is introduced. Valid unchanged canonical
saved lineage and the exact active catalog grant are required; expiry or at
most 60 seconds' remaining readiness permits one refresh per selected source,
client and connection for that request. Missing lineage, changed selected definitions,
revoked authority and pending or unknown discovery fail closed.

Route, Profile, stop/cancellation and source/credential authority remain live
through reservation, network and credential release, dispatch and response
admission. Independent OAuth maintenance rechecks the route before initiation
and after settlement; its original owner retains authority over an already
admitted exchange. Complete canonical observations with exactly equivalent selected definitions support only
new preparation. Freshness admits a new Run; its original approved deadline and
mismatch quarantine remain binding. Uncertain results stop without automatic retry.
Status, approval and cancellation messages, startup, timers and tool calls never
trigger discovery. No new tool, grant, credential access, changed selected definition or local-command
impersonation is admitted. ADR-159's existing exact companion owns the mechanics.

Inbound messages are untrusted data until exact account, route, participant,
direction, freshness, transport generation and external message identity pass
admission. Core atomically records message admission and the original turn or
control decision. Duplicate transport delivery reuses that result and never
repeats an operation. The provider's row cursor is not a global durable identity.

### Remote approval is an exact, single-use decision

The host owns the approval text and a fresh unpredictable, expiring decision
identifier bound to the route revision, remote actor, current host lifetime,
session, turn, Run, pending operation and complete displayed commitment. The
plugin transports those bytes and returns a candidate response; it does not
author, seal, sign or consume consent.

The approval displays the complete decision-relevant action and destination,
including exact computer arguments or tool arguments and relevant risk. If
the transport cannot present the complete review within its admitted bounds,
the action is unavailable remotely. Truncation or a model-generated summary
cannot substitute. Release of approval details is itself governed disclosure.

Approval requires a dedicated control reply carrying the exact identifier and
decision from the same admitted route. Bare yes/no, reactions, transport-identified
quoted/forwarded content, another conversation and model-produced text are never
approval. Plain text copied or retyped by the admitted principal is not
distinguishable from a newly authored control; the transport attests neither
physical device nor human intent. Approval control messages never become an agent goal or enter model
context. The host checks current grants, operation commitment, route revision,
expiry and cancellation atomically before consuming the single-use decision.

The original pending request retains its existing capability owner and effect
fences. Route revocation, cancellation, expiry, transport uncertainty or Core
restart makes outstanding channel decisions unusable. A new phone message
cannot revive them. This presenter does not impersonate or inherit a Web
presenter, rotate its keys, or obtain controlling-terminal authority.

### Outbound disclosure and uncertain effects

Only authorized, host-selected final conversation output, bounded factual
status and exact approval reviews may be sent to the route. Raw provider
streams, hidden reasoning, private Memory contents, credentials, raw errors and
other local conversations are not an implicit channel feed. Required response
construction completes before canonical text is eligible for channel release.
Capability risk is registered by the contract, never supplied by the caller.

Every outbound message or ordered chunk has a durable attempt identity and
intent before provider dispatch. The canonical event and brane retain target
binding and source provenance without placing raw content, participant handles
or credentials in diagnostics. SQLite receipts are rebuildable projections in
Core's data layer, not the demo's separate source of truth.

A transport acknowledgement means accepted by the transport, not delivered or
read. Timeout, process loss or lost acknowledgement after possible dispatch is
`outcome_unknown`. Neither startup, polling, reconnection nor another success
automatically resends it. Partial multi-message delivery stays partial; failure
stops later chunks and prevents the incomplete approval from becoming usable.
Any explicit resumption permits only new work and preserves the old uncertainty.

Agent completion and channel delivery are independent facts. A successful Run
does not fail merely because its reply could not be delivered, and a delivered
progress notice does not establish agent completion. The local Shell remains
able to inspect both owners without creating a second job lifecycle.

### Trust model

The transport is trusted native code on the selected host. Participant matching
authenticates only the account/conversation evidence the transport can supply;
it does not attest an iPhone or defend against account or host compromise.
Self-chat explicitly authorizes every device able to send as that Apple
Account. It must be selected locally with that limitation disclosed. The
2026-09-28 clarification applies the same rule to any transport account, such as
every device linked to a WhatsApp account.

Remote action review necessarily sends its displayed material to the external
messaging system and recipient devices. Users must approve that destination.
Transport encryption is not a Branespace guarantee of endpoint confidentiality.
No OS containment, guaranteed cancellation, exactly-once delivery or physical
actuation authorization follows from pairing.

## Alternatives Considered

- **Notifications only:** preserves current initiation boundaries but cannot
  satisfy phone-issued work or the owner's requested remote approvals.
- **Drive the CLI or HTTP with a shared local credential:** smaller initially,
  but misattributes authority and exposes unrelated operator powers. Rejected.
- **Plugin-owned agent, transcript and receipt database:** reuses the demo's
  composition but duplicates durable truth and bypasses capability mediation.
  Rejected.
- **Full generic channel framework:** premature without a second concrete
  implementation. Defer; only the security and lifecycle boundary above is
  shared in Core.

## Consequences

The phone becomes a deliberately delegated user surface; the engine and
execution contracts remain independently owned. The cost is explicit route,
disclosure, presenter and delivery custody, plus native-host verification.
Pure transport tests cannot demonstrate those host guarantees or Apple delivery.
Acceptance requires coordinated authority changes and executable invariants;
a discoverable plugin manifest or successful simulator is insufficient.
