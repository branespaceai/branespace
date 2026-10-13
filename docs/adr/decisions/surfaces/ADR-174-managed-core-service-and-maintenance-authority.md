# ADR-174: Managed Core Service and Maintenance Authority

Date: 2026-10-05

## Status

Accepted

The owner selected trusted service mediation, private initial datasets and an
administrator-governed deployment, then authorized implementation on 2026-10-05.
This decision authorizes the boundary, not unverified network exposure or
production eligibility.

Amended in place on 2026-10-05 within the authorized enrolled-node boundary to
select opaque purpose-bound credentials, native TLS and separate prior-attempt
evidence custody. The registered Engine remains on its origin Core.

Amended in place on 2026-10-05 after the owner's explicit queue-lifetime choice:
unaccepted managed inputs require fresh human sign-in and explicit Resume after
sign-out, expiry or restart. Enrollment alone does not introduce unattended queue
delegation. The pre-Core setup clarification preserves independent maintenance
authority under ADR-175 without adding a workspace or emergency login.

Amended in place on 2026-10-05 for owner-approved same-deployment restoration,
coordinating retained custody with ADR-173 reconfirmation and ADR-175 lineage.

Amends: ADR-023, ADR-040, ADR-132, ADR-134, ADR-164

Builds on ADR-173, ADR-175 and existing effect-owner contracts.

## Admission Gate

- **Concrete pressure:** teammates need separate local Cores with access to one
  enterprise deployment without receiving credentials that bypass privacy.
- **Durability:** the choice assigns canonical shared custody, network authority,
  execution ownership, maintenance and compatible client admission.
- **Alternatives:** direct shared DB credentials bypass application policy;
  per-user schemas do not provide one managed authority; desktop leader election
  adds availability machinery; deferral prevents the requested enterprise mode.
- **Novelty:** loopback browser authority and local supervisor rollover neither
  authenticate remote users nor arbitrate cross-host namespace maintenance.
- **Stability:** the topology does not depend on database engine, process manager,
  identity vendor, endpoint spelling or one client release.
- **Ownership:** Core owns resource/effect rules and shared canonical state;
  application composition owns the service; operators own deployment maintenance;
  storage adapters enforce the required persistence primitives.

## Context

Database credentials neither prove human identity nor enforce kernel policy.
Another node's startup cannot establish that an origin's work stopped. A trusted
service mediates access between independent clients and enterprise persistence.

## Decision

### One designated Core authority

Managed service is a Core deployment role, not a second implementation of kernel
policy. `app/server` composes the service; inbound surfaces carry authenticated
protocols; kernel services own authority/state machines; storage adapters own SQL.
One active service owns each Core namespace in the initial profile. No automatic
leader election, failover or client-promoted master is admitted.

The administrator selects the storage adapter and destination. Teammates choose
to join the service address and authenticate, without its DB credentials or DDL
authority. Their local Cores retain independent personal state and explicit
execution custody. Joining does not upload personal history. Managed canonical
state has one owner: local clients do not maintain competing writable mirrors,
offline shared-write queues or implicit synchronization.

Service continuity does not depend on an administrator's login or desktop being
open. A dedicated always-on deployment is the normal composition. More than one
human may hold bounded administrator roles. Initial administrator authority is
explicitly provisioned, never awarded to the first person who signs in. An
administrator controls enrollment, trusted issuer policy and maintenance; private
content and infrastructure trust remain governed by ADR-173.

Shared SQL does not share content. ADR-132's bounded private import and exact-version
retrieval use the service's protected volume under current ADR-173 resource authority.
A digest or SQL reference grants no download authority; node-local plugin files,
provider-private stores and vaults remain local. These operations do not change
Agent attachment or effect contracts.

### Authenticated admission, disclosure and execution

Managed network composition uses authenticated TLS and explicitly configured
trust. It supplies the distinct host-authored `managed.http` origin only after
ADR-173 identity and context verification. Every admitted managed command needs
an explicit descriptor; this is not permission to expose existing local commands
wholesale. A local bearer, browser binding, caller actor header or peer DB access
is not managed identity. Read operations require the same resource scope even
though they remain outside the mutation command gate.

Before new command/dispatch or bounded content release, the service verifies its
current namespace/history/generation, compatible contract, permitted operating
phase and current Core membership/resource authority. This includes cached
results, object bytes and stream batches. Failure to establish required current
Core authority denies new authorization. A cached authority revision alone is
insufficient. Disclosure and dispatch have explicit authorization linearization
points; revocation committed before that point defeats a new grant. Previously
authorized bytes/effects may arrive or occur later and cannot universally be
recalled. No open stream gains indefinite authority at connection time.

Managed client compatibility uses authenticated versioned API and execution
contracts, not SQL schema equality or an assumption that all application versions
match. Each service release declares a finite tested supported set. Unsupported
or security-obsolete contracts fail before disclosure/effects with a bounded
upgrade-required result. Independent personal mode remains available.

An admitted execution binds exact operation/attempt, principal, space, history,
origin node and runtime generation. Origin-node execution is the initial profile;
another teammate's runtime must not steal or recover it. Claims, revision checks
and publication fences cover every background owner, including turns, routes,
queues and schedules. Missing local resources report unavailability rather than
selecting another computer, vault, Memory provider or credential silently.
Plugin desired configuration and node-installed readiness are distinct facts.

Node authority is explicitly enrolled and purpose-bound; possession of a user's
session alone is not a generic executor credential. Agents and remote executors
receive only the operation authority they require, never reusable human browser
sessions or a service locator. Existing capability, approval, egress and effect
owners still govern dispatch. Leases, missed heartbeats and disconnection do not
prove an external action stopped. Unknown effects are never replayed.

### Initial enrolled-node authentication profile

The initial profile uses independently generated, high-entropy opaque credentials
with HTTP Bearer authentication over authenticated TLS. The origin Core keeps
raw credentials in its secret vault; an explicitly authorized Core operator
enrolls only a public credential identifier and verifier digest. Canonical
enrollment facts bind the node, principal/context, namespace/history, purposes
and credential revision. Human access tokens, local browser bearers and caller
identity headers are not substitutes. Credential possession authenticates an
enrolled executor, not a non-copyable physical machine or an effect result.

New work requires current credential, enrollment, membership, resource and
namespace authority at the existing admission boundary. The registered Engine
executes on that origin Core; closed operation-specific callbacks invoke the
service's existing policy and canonical Job/Run/Move owners. There is no generic
storage RPC or node-authored competing canonical lifecycle. Provider credentials
and node-local policy remain under the origin Core's custody.

Prior-attempt evidence uses separate opaque authority bound to the exact node,
namespace/history, operation, attempt and retained evidence contract. Its purpose
admits only bounded evidence intake, never new dispatch, continuation or content
disclosure. Unresolved attempt authority and custody remain until explicit
settlement or disposition; an elapsed timer does not silently discard them.
Compromise revocation denies intake using that credential while preserving
outstanding custody and unknown facts. Operator disposition does not claim that
effects stopped, authorize replay or rewrite terminal history.

The first network composition terminates TLS natively and disables proxy-header
interpretation. TLS and node identity must not be inferred from caller-supplied
forwarded-protocol or client-certificate headers. A later proxy or certificate
authentication profile requires verified transport provenance and exact node
binding. Credential rotation and disposition preserve canonical attribution;
raw credentials never enter ordinary settings, events, command arguments, logs
or test evidence. This bounded authentication profile is not an OAuth issuer or
an alternative human account system.

### Planned maintenance and migration exclusion

Managed service startup requires effective exclusive namespace ownership.
Accidental duplicate launches and stale replacements must lose mutation and
disclosure authority. Replacement is deliberate and fenced; reconnecting does
not revive an older generation. A row lease expiring is not by itself proof that
an old process or DDL operation stopped.

An authorized maintenance composition owns upgrades, not ordinary clients or
feature plugin activation. Runtime credentials cannot change schema. Maintenance
authority is explicitly provisioned for the exact deployment independently of
Core role tables being repaired and any unavailable cohosted ID service. It is
bounded operator authority, not a hidden emergency login. Repair still requires
reachable storage and verifiable target identity.

The namespace moves through ready, draining, migrating and recovery phases.
Drain closes new user/background admission, preserves outstanding operation
custody and settles or proves abort of intersecting transactions. Before DDL,
ordinary data-read/disclosure admission is closed and no conflicting transaction
may remain or begin. The maintenance barrier intersects the ordinary transaction
gate; a lock excluding only other migrators is insufficient. No SQL transaction
spans external work. A disconnected executor is not an open SQL transaction and
drain cannot declare its effect stopped.

The storage adapter verifies checksummed history, maintains effective exclusion
through its DDL/implicit-commit semantics, records recoverable progress and stops
new steps on loss of authority. It cannot grant a second runner admission merely
because a timer expires. Partial migration leaves the affected namespace in
visible recovery until independently authorized repair proves compatibility.
Starting an old binary is not schema rollback. A Core upgrade never migrates ID;
each owner has independent credentials and migration history.

Native pre-Core setup authority admits only the selected service's initial
provisioning or existing operator-maintenance operations. It grants no workspace
membership, audit authority, SQL-role elevation or emergency login. Maintenance
of an existing managed namespace still requires explicit drain, the namespace
barrier and exact generation/history/provider checks, even when identity or normal
Core is unavailable. Loss of the setup transport does not end an operation's
maintenance custody or authorize retry. Boot credential recovery cannot delete or
replace credentials that an initialized or uncertain namespace may reference.

### Restoration and retained work

ADR-175 restoration uses independently authenticated maintenance authority.
External admission closure intersects every supported service and operator path;
already-open handles cannot continue by trusting only the restored database.
Stop new work and disclosure, drain native transactions and exclude old service
owners before replacement. An unreachable executor is not an aborted effect.

Before reopening, preserve the complete current tail and review content-free
provenance for newer work, deletion exclusions and unresolved attempts.
An unavailable tail keeps recovery closed. Each reference binds history and attempt;
sequence numbers alone cannot identify facts across restored branches. Missing
evidence is not proof of no work. Independently authorized operator disposition
records its limits and does not claim stopped effects, successful completion or
replay authority. Unknown and terminal history are never rewritten.

The retained old-history work path admits only operator review and disposition
of content-free metadata. That path does not import secrets or bodies, accept
old-history executor credentials, recreate live attempts or automatically retry
work; selected backup content restoration remains governed by ADR-175.
Historical pending work and cleanup do not acquire new dispatch authority through
restoration. Later bounded cleanup needs the exact owner's current-history proof.
Ordinary new work and disclosure require ADR-173's renewed authority and the
matching external and canonical history admission; restoration cannot elect a
second service or make a teammate's node recover another node's work.
ADR-134 current-history cohorts alone bound new intake and start paused;
historical reads require current authority and verified lineage, never old proof.

### Managed pending-input promotion

ADR-134's pending inputs remain unaccepted intent. In managed mode they inherit
the conversation's private resource scope and retain their exact enrolled origin.
Queue content belongs to the service's object custody. Another client's startup,
an available node or a current default cannot retarget or recover the intent.

Explicit Resume authorizes a process-local promotion arm bound to the exact
memory-only human session, active context, enrolled origin and canonical queue
control revision. Sign-out, human-session expiry or replacement, context loss and
origin restart close new promotion admission. Fresh sign-in alone does not restore
that arm: explicit Resume is required. Browser visibility does not govern it.
No human token or implicit unattended-execution delegation is persisted in the
queue or given to an Engine, provider or plugin.

Each promotion also supplies fresh human API proof and current enrolled-origin
proof to the service. At acceptance the service rechecks proof freshness, current
membership/private ownership, namespace and operating phase, exact queue head and
revision, captured selections, runtime/grants and competing intake. The head's
acceptance link, turn, participating canonical facts and receipt commit in one
selected native transaction. Ordinary direct submission continues to reject
pending-input ownership; a queue is admitted through its own exact owner seam.

Closing the local arm stops future claims. It cannot recall an already claimed or
on-wire promotion, make local sign-out an immediate global issuer revocation, or
prove that a remote acceptance did not commit. Such work retains its exact attempt
custody and may finish only the accepted attempt. Human-session loss does not
retroactively revoke that accepted work or its separate evidence intake. Failed,
interrupted or uncertain handoffs hold/pause remaining inputs for explicit review;
neither Resume nor a new login replays them or starts the next head implicitly.

### Prior-attempt evidence survives loss of new-work authority

Current login/membership or client-version denial must not automatically discard
facts from an already dispatched operation. A separate bounded intake can accept
authenticated evidence bound to the original namespace/history, operation,
attempt, node, purpose and retained evidence contract. The contract owner
validates facts; correlation alone does not prove success. This intake grants no
new command, resource disclosure, effect, retry or Run continuation.

An upgrade retains a schema-safe compatible intake or preserves executor custody
and blocks the upgrade until an explicitly approved safe disposition exists.
Supplemental evidence, settlement of a still-eligible live attempt and disclosure
are separate operations. Existing `outcome_unknown` terminal history is never
silently converted to success, assigned a success receipt, resumed or replayed.
No historical effect-state recovery transition is introduced by this decision.

## Precedence

- ADR-023 gains only the separately authenticated managed origin and explicit
  descriptors. Existing local origins do not inherit its authority.
- ADR-040 remains the local loopback/browser profile. Its shared non-identifying
  bearer and local idempotency scope cannot authenticate a managed teammate.
- ADR-132's managed counterpart retains its material/attachment boundaries;
  private service custody and history-scoped receipts do not widen personal import.
- ADR-134's recovery is constrained to exact admitted node/attempt ownership in
  managed mode. Startup on a different client is not evidence of interruption;
  managed pending-input promotion additionally requires the exact human-session
  Resume arm and fresh human/enrolled-origin proof. Existing personal lifecycle
  and uncertain-outcome semantics remain intact.
- ADR-164's local supervisor may still replace its own local generation. It
  cannot elect a service, take enterprise namespace ownership or run managed DDL.

## Consequences

The service enforces enterprise privacy without desktop SQL credentials. It
requires authenticated service/executor protocols, operator maintenance and managed
outages while Personal stays independent. Adapter fencing, authentication, all
disclosure paths and interrupted migrations need real-interface proof before exposure.
