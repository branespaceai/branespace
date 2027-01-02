# ADR-001: Storage Substrate, Canonical Event Ledger, and Multi-Engine Persistence

Date: 2026-12-09

## Status

Accepted

Consolidates the foundational storage substrate, forward schema migration, and canonical
event-ledger architecture across all supported relational engines. Cross-references refer to the
consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Branespace is local-first by default while supporting personal desktop nodes and managed server
deployments across five first-class relational database engines: **SQLite** (bundled default),
**PostgreSQL**, **MySQL**, **Oracle**, and **SQL Server**.

Application and domain logic in the kernel must be implemented once against engine-neutral ports
without SQL dialect branching, while every admitted storage engine preserves identical canonical
history, transactional atomicity, authority verification, schema evolution, and
uncertain-outcome safety. Furthermore, because ordinary plugin lifecycle state and capability
grants reside inside the Core database (`ADR-004`, `ADR-006`), the storage adapter required to
open that database cannot be authorized through database-backed feature plugin activation
without creating a circular boot dependency.

## Decision

### 1. Multi-Engine Package Boundary and Single Business-Logic Layer

The kernel (`branespace/kernel`) owns engine-neutral domain primitives, state machines, ports,
and services; it must never import database drivers, embed SQL, or branch on concrete storage
engines. Concrete SQL, dialect DDL/DML, migration resources, and connection transports live
exclusively under `branespace/data_layer/{common,sqlite,postgresql,mysql,oracle,sqlserver}` or
an explicitly admitted startup storage infrastructure package. Neither `bootstrap`, `surfaces`,
nor `app/services` may own database queries or schema routines.

SQLite remains bundled and selected by default for blank local nodes. Independent Core owners
and managed administrators may select any admitted storage adapter; managed teammates
(`ADR-016`) select the managed service rather than its backing database. If a selected storage
adapter, namespace, or remote server is unavailable or incompatible at startup, Core fails
closed into guided recovery and **never** silently falls back to a new or empty SQLite home.

### 2. Pre-Core Infrastructure Admission, Native Setup Custody, and Credential Vaulting

Startup storage adapters undergo independent pre-Core infrastructure admission—using inert
manifest discovery, exact API-digest and artifact-digest verification, and engine
capability/version checks—before Core opens. Stale packaged storage adapters fail before import
and incomplete lifecycle contracts fail before readiness (with no no-op closure, private
bundled-provider fallback, or global connection cache). There is no generic pre-Core plugin
runtime or ambient capability handle: storage factories receive only the verified artifact
revision, destination, and read-only credential resolution.

Host-owned bootstrap custody records only the selected provider and contract, destination,
expected store and namespace identity, vault `SecretRef` handles (`ADR-005`), and bounded setup
or maintenance intent—never application data, permissions, events, Jobs, or a durable browser
credential registry outside the selected Core database. Interrupted publication retains exact
operator intent rather than older or arbitrary installed bytes.

Interactive storage setup from a Shell or same-origin proxy requires an explicit native OS-user
action bound to process, home, Origin, and purpose that establishes short-lived, memory-only
session custody (renewable only within that authorized tab under a bounded lifetime via a
separate rotating single-use memory-only renewal credential, and retired on reload, tab closure,
or normal Core startup). Setup authority verification precedes request-body parsing, destination
disclosure, and credential resolution; setup routes select no arbitrary code, SQL, or home,
enter no ordinary Core, plugin, capability, or account routes, and cannot be promoted into
normal Shell authority. Ordinary Shell authority, loopback reachability, handoff tokens
(`ADR-017`), or passing transient connectivity probes confer zero setup or creation authority.
Lost renewal responses permit current-state inspection without replaying database, vault, or
maintenance actions, while already-dispatched native operations settle independently under full
maintenance exclusion until settlement or retained recovery (normal Core requires settled
selection, ended setup, and fresh Shell authority, and setup recovery neither admits a foreign
database nor defines a restored-history transition).

Fresh native setup verifies target eligibility with both roles before storing new interactive
credentials or publishing initial coordinates or a binding. Test connection and Create enforce
the same supported server majors. The initializer rechecks its actual connection before claiming
a namespace. A successful probe grants no authority. A staged identity resumes under its existing
custody rules, and opening an existing workspace does not repeat fresh setup admission.

Database credentials reside in an independent secret vault (`ADR-005`) referenced by `SecretRef`
handles—host-generated `os:` references for interactive setup custody, and operator-supplied
`ADR-005` vault references for managed or headless deployments (never host cleanup
targets)—never in DSNs, settings tables, logs, telemetry, errors, or prompts. Host vault
creation reserves unique `os:` references without overwriting existing items. Because vault
mutation and database admission are non-atomic, durable ownership adoption precedes publication,
uncertain writes require exact owned readback rather than blind replay (absence alone does not
prove non-write), abandonment preserves unresolved custody and references while live owners
exist, orphan cleanup requires never-adopted settled records, and bounded retention fails closed
rather than evicting unresolved custody. Cooperative bootstrap and vault checks do not claim
isolation against same-user or OS administrators. Server connections verify TLS identity via
system/driver trust stores or digested public CA certificates (rejecting private keys); only
unencrypted personal `local-tcp` destinations (never auto-selected) restrict to literal loopback
or pinned `localhost` without DNS resolution, and network destinations never downgrade TLS.

### 3. One Normalized Relational Instance Database and a Separate Physical File Store

One selected database holds all instance-owned structured state—canonical events, branes and
typed relations (`ADR-002`, `ADR-007`), conversation turns (`ADR-010`), domain records
(`ADR-008`), Memory revisions (`ADR-011`), embedding vectors and serving-slot bindings
(`ADR-009`, `ADR-012`), operational status and notifications (`ADR-003`), schedule occurrences
(`ADR-020`), deletion tombstones (`ADR-010`), idempotency receipts (`ADR-016`), and migration
ledgers. Schemas enforce at least third normal form (3NF) with equivalent keys, foreign keys,
uniqueness, and domain constraints across all five engines; serialized JSON documents or EAV
tables must not hide relational entities. Canonical immutable event envelopes and declared
opaque payloads retain exact encodings without substituting for relational integrity, and any
explicit denormalized projection names its canonical inputs and rebuild semantics.

Inside the Core database, "plugin-private" state means logical contract ownership and
capability-scoped access (`ADR-006`, `ADR-008`, `ADR-011`), never raw Core SQL access,
cross-plugin table reads, or shadow SQLite files. Single-home cross-process Memory coordination
uses OS shared/exclusive file locks (one code generation per home) holding zero corpus or
permission truth, while selected-database transactions own canonical generation predicates and
atomic writes. External plugin-owned databases (`ADR-006`, `ADR-008`) require explicit
connection, secret-reference, and capability policy and inherit zero Core authority; labeling
Core-managed state external evades no custody.

Large or opaque binary artifacts (PDFs, images, audio, video, uploads, and generated files;
`ADR-007`) reside behind a dedicated physical file-store boundary (local filesystem custody in
current deployments; a separately admitted remote object store remains a future extension, not
implemented) while their identities, cryptographic digests, relations, and lifecycle state
reside in the selected database, coordinated through explicit file/database effect
reconciliation rather than SQL BLOB storage.

Engine cohosting obeys strict namespace isolation:

- **SQL Server** requires one dedicated database per Core instance (Identity and other
  applications use separate databases). Whole-database native backup and restore operate through
  a DBA-provisioned media directory restricted to the Core OS account, SQL Server service, and
  administrators; the adapter verifies strict ACL custody (rejecting symlinks or broader access
  without altering system permissions) and streams media in bounded chunks without server-wide
  SQL privileges or row-reconstruction fallback, retaining Core-only archive custody and exact
  media records on unknown backup outcomes without replay.
- **PostgreSQL, MySQL, and Oracle** may cohost Identity (`ADR-004`) and Core only in separately
  owned schemas/namespaces with distinct credentials, privileges, and migration histories—never
  via table-name prefixes, cross-owner joins, foreign keys, or shared transactions. OIDC remains
  the sole Identity-to-Core boundary.

### 4. Canonical Append-Only Event Ledger and Rebuildable Projections

The `events` ledger is canonical append-only historical truth. Each appended event records a
stable identifier, monotonic sequence number, event type, source, canonical JSON payload,
timestamp, and optional actor attribution (actor metadata records attribution only, never
resource or security-space authority; `ADR-004`).

Every admitted adapter enforces append-only immutability at the database layer (via triggers or
engine-native constraints rejecting `UPDATE` and `DELETE` on `events`) and guarantees
**committed-prefix ordering**: once any reader observes committed head sequence `H`, no
subsequently visible committed event may carry sequence `<= H`. Sequence allocation alone is not
commit order; Core writer serialization holds database-enforced exclusion across authoritative
writer reads through commit unless an explicit architectural amendment proves equivalence.

Mutable tables are either rebuildable projections or explicit current-state registries enforcing
state-machine compare-and-swap (CAS) invariants. Meaningful state transitions append their
canonical events, update synchronous projections or CAS registries, and record command receipts
atomically within one database transaction.

### 5. Coherent Persistence Sessions, Host-Owned Closure, and Uncertain Outcomes

Core services consume coherent persistence sessions rather than raw driver connections. Each
session binds exact store, namespace, and history identity, enforces coherent multi-query read
snapshots and exact affected-row/CAS checks, bounds lock and lease lifetimes, and cleans up
connection state before pool return. The pool owns transport settings: unchecked raw connection
mutation, failed cleanup, or unknown native state retires the transport, and pool return
preserves external history custody. Feature plugins cannot close shared storage. Host-owned
closure fences new work and leases, settles active consumers and readers, closes storage, and
only then releases maintenance exclusion; **timeout is not settlement** (active resources and
failed cleanup must be reported). Closure is idempotent, unused closure reads no credentials,
and closure never undoes an acknowledged commit.

Four execution invariants govern every persistence operation across all five engines:

1. **No external I/O inside database transactions:** no database transaction or connection lease
   may span model inference, network or MCP requests, computer execution, or external effects.
2. **Rollback-sensitive transaction and callback witnesses:** because a committed-change counter
   cannot detect whether an outside callback mutated local transaction state and rolled back a
   savepoint, adapters run native transaction-identity and mutation checks at visit entry and
   exit, after each indivisible adapter-owned write command or fragment, and immediately before
   and after any callback outside the adapter (omitting intermediate probes only across an
   uninterrupted segment of fixed, adapter-owned reads on an untouched connection; unknown
   native state invalidates the visit). Schema, trigger, privilege, and dynamic-layout structure
   is audited at startup, physical connection open, and owned maintenance; a fresh (non-MVCC)
   schema-revision check detects another Core's maintenance for transport reopen/re-audit, while
   privileged out-of-band schema, trigger, or grant changes require close and restart.
3. **Fresh direct authorization at irreversible exits:** immediately before any irreversible
   exit—transmitting content to a model, provider, plugin, or worker; dispatching a tool;
   releasing a credential; or consuming an approval (treating an uncertain exit as an exit)—Core
   **reads fresh from the database** the rows directly authorizing that exit: the applicable
   grant, consent, binding, turn state, and cancellation. Direct authorization rows never rely
   on a cached proof. Non-authorization facts within one prompt may be retained by the prompt
   owner only while a fresh database-verified dependency change proof excludes intervening local
   and cross-process writes, time-based semantic deadlines (consent, credential, and catalog
   TTLs) remain unexpired, and local writers have verified mutated rows inside their own
   transaction and settled acknowledged commit and cleanup (unclassified mutations or unknown
   outcomes invalidate reuse; wake signals carry zero authority). Cached observations never carry
   secrets, live handles, permission decisions, or message text across prompts, and never survive
   a human wait, rollback, or restart.
4. **Uncertain-outcome preservation:** persistence outcomes distinguish `committed`,
   `confirmed_aborted`, and `outcome_unknown`. A lost commit acknowledgement remains
   `outcome_unknown`; an acknowledged commit with unconfirmed cleanup remains `committed`,
   withholds automatic continuation, and retires the transport. Neither state may be converted
   into abort/failure or automatically retried when a mutation or external effect may exist.

### 6. Checksummed Forward-Only Schema Migrations and Engine-Specific DDL Recovery

Core database schema changes are explicitly architect-reviewed, packaged, forward-only,
zero-padded numeric migration resources recorded in the Core migration ledger
(`kernel_migrations` on SQLite; `core_schema_migrations` on server adapters) with version, name,
and SHA-256 checksum—without ORMs, down-migrations, or schema autogeneration. Neither runtime
services, workers, nor plugins may synthesize or execute ad-hoc Core DDL. Duplicate versions,
unrecognized or newer already-applied versions, or altered names/checksums fail closed before
execution, and top-level migration scripts must not manage outer transactions. The `0.1.0`
fresh-install baseline is immutable; subsequent schema evolution appends checksummed forward
migrations, and backup recovery accepts only release-declared transformation routes.

Engine adapters enforce deterministic migration execution and recovery by native DDL class:

- **Atomic transactional-DDL adapters (SQLite under `BEGIN IMMEDIATE` and PostgreSQL)** execute
  each migration script and its ledger receipt inside one atomic database transaction.
- **Retained-receipt DDL adapters (MySQL, Oracle, and SQL Server)** persist `outcome='started'`
  receipts in `core_schema_migrations` before dispatching DDL under exclusive maintenance
  custody, verify valid compiled native objects and enforced/trusted constraints and triggers,
  and transition receipts to `outcome='applied'`. An unsettled `'started'` receipt is never
  assumed rolled back and never authorizes blind DDL replay; recovery requires explicit operator
  authority and fresh catalog verification (plus per-object step-journal and catalog
  reconciliation before cooperative stop or resume in §7 domain-record DDL).

A paired default Personal workspace review (`ADR-017`) only records update participation by
reading the selected store and grants zero maintenance authority. Forward migrations execute
only under explicit operator maintenance custody (personal CLI/setup or `ADR-016` managed
maintenance) or, during a normal desktop update, when delegated by the supervised native updater
(`ADR-018`) after runtime shutdown and exclusive maintenance acquisition for an unchanged
provider, destination, namespace, and store (binding verified artifacts, forward scope,
compatibility, and recovery prerequisites before file replacement; never delegating downgrade,
restoration, or uncertain replay). Changed providers or destinations, unavailable storage,
missing authority, or destructive, incompatible, or uncertain migrations require guided
recovery.

### 7. Bounded Operator-Admitted Online Vector and Domain-Record DDL

Ordinary runtime database sessions hold DML and query privileges only; feature plugins never
receive SQL executors, credentials, object names, or DDL callbacks. Only bounded native vector
provisioning runs online; all other schema changes and record preparations require exclusive
offline maintenance. Both bounded workflows execute DDL solely through closed adapter ports
using separate operator credentials and durable intent/catalog reconciliation:

- **Online native vector provisioning (`ADR-009`, `ADR-011`, `ADR-012`):** explicit embedding or
  index configuration may provision, populate, and retire engine-native vector tables and
  ANN/cosine indexes (fixed-dimension per-space structures or at most two immutable serving
  slots per semantic scope) without altering canonical Core tables; queries, discovery, and
  plugin activation never provision vector objects. Indexes preserve compatibility across
  provider patches only when verified historical activation and artifact provenance reconstruct
  an unchanged complete semantic descriptor—provider/plugin, model and revision
  (`revision_kind`, `revision_id`), dimensions, query and document preprocessing identities
  (plus `aligned_modalities`, `retrieval_pairings`, and text/raster query and document
  preprocessing identities for multimodal spaces), encoding, normalization, and distance
  metric—under a current runtime grant. Promoted slots remain readable under query custody until
  successor promotion and reader drain complete (active readers, failed cleanup, or unresolved
  effects block reclamation without adding slots; incompatible selection never silently
  re-embeds, and unsupported dimensions or metrics fail visibly without truncation or silent
  unbounded exact-scan fallback).
- **Plugin-declared domain-record preparation (`ADR-006`, `ADR-008`, `ADR-018`):** inert
  `ADR-008` field, child, and key declarations are compiled and prepared offline before plugin
  activation, committing native fields and keys atomically with record content, graph, events,
  projections, and idempotency. A supervised Web request never runs DDL or reports activation
  success: it records a pending native preparation handoff (`ADR-018`) executed once by the
  exclusive native owner only after HTTP completion and proven Core shutdown under revalidated
  store/history identity, declarations, and preserved HTTP actor/Origin authority—never
  substituting CLI authority, with unsupported Web topologies refusing before any effect
  (requiring durable activation and verified new-runtime correspondence; crash resume requires
  original authority, a settled prior DB owner, and unambiguous journal/catalog evidence, and
  historical record tables survive uninstallation).

### 8. Exclusive Maintenance Barriers and Same-Deployment Restoration

Storage replacement, schema migrations, domain-record DDL preparation, and backup/restore
require full maintenance exclusion: personal deployments fence all runtimes and commands through
shutdown and settlement, and managed deployments enforce `ADR-016` operator, drain, and
transaction barriers. Hot-switching storage or replacing Core storage via plugin lifecycle is
forbidden. Ordinary maintenance preserves store identity and never advances history; only
controlled restoration advances history. Backup capture requires settled work, exclusive
maintenance, and typed digest verification across the database export, physical file store, and
non-secret configuration.

Same-deployment restoration requires a separate owner action targeting the same provider,
destination, and immutable store identity—without managed enrollment, cross-deployment transfer,
cloning, downgrade, or missing-tail recovery—gated by an external restore anchor outside both
the database and restored home payload (never reconstructed from a candidate database):

1. Restoration fences admission and captures the complete current tail—an unavailable tail keeps
   recovery closed—preserving `ADR-010` deletion exclusions (old-history cleanup requires
   separate current-history admission) and surfacing newer or unresolved work for review without
   claiming external effects were undone.
2. Restoration verifies database, file-store, and configuration digests and never rewinds
   cohosted Identity namespaces.
3. Earlier-schema backups transform forward only via adapter-declared, tested routes in an
   isolated workspace—never via archive SQL, downgrade, fabricated events, or sequence
   renumbering—retaining custody on partial failure without blind retry.
4. Runtime reopens only after a canonical history-transition receipt, the external restore
   anchor, and boot admission agree (uncertain publication stays closed and settles only by
   exact readback without replay, rollback, or new history minting). Post-restore `ADR-004`
   authority reconfirmation is mandatory, and restored schedule, queue, or routing receipts
   (`ADR-010`, `ADR-020`) never authorize automatic replay. This anchor blocks candidate-DB
   reconstruction and detects unilateral DB replacement without claiming detection of every
   out-of-band same-history rollback or joint DB-plus-anchor rollback.

## Consequences

All five SQL engines share a single engine-neutral kernel business-logic layer with
deterministic local-first defaults, database-enforced append-only history, normalized 3NF
relational integrity, and explicit uncertain-outcome safety. Consequently, there are no
down-migrations, ORM abstractions, silent SQLite fallbacks, or runtime plugin SQL privileges;
every Core DDL change is explicitly architect-reviewed and packaged; and retained-receipt DDL
engines (MySQL, Oracle, and SQL Server) require explicit receipt, journal, and catalog
reconciliation during maintenance and recovery.
