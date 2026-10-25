# ADR-175: Startup-Selected Core Storage Adapters

Date: 2026-10-05

## Status

Accepted
Owner-approved 2026-10-05: immutable initialization and separate native vault setup/restoration;
ADR-173/174 and ordinary Shell/vault/onboarding authority remain unchanged.
Clarified 2026-10-09/10: selected persistence preserves ADR-010/121/122 authority and uncertainty;
startup factories receive admitted inputs, not bootstrap/discovery authority.
Owner-approved 2026-10-12: transient setup probes; personal loopback TCP, verified TLS otherwise.
Owner-directed 2026-10-16: one selected database, at least 3NF, holds relational content/vectors;
physical files remain separate. Fresh databases/dev reset replace legacy import work.
Owner-approved 2026-10-17: separate operator authority for ADR-161 online vector preparation;
ADR-013/150 record preparation retains exclusive maintenance and historical schema custody.
Runtime DDL remains forbidden; optional external plugin databases retain ADR-154 authority.
Owner-approved 2026-10-16: ADR-162 updates delegate exact compatible-storage admission only.
Owner-approved 2026-10-18: personal backup and explicit recovery need no managed enrollment;
updates delegate capture, never restore. Selected sessions expose caller-captured history only.
ADR-162 retains fresh native pairing; ADR-134/171/172 retain historical work without replay.
Owner-approved 2026-10-22: forward recovery retains admission; SQL Server uses dedicated databases.
Owner-approved 2026-10-22: SQL Server native media uses explicit DBA-provisioned shared custody;
final archives and recovery anchors remain private to Core ownership.
Owner-approved 2026-10-24: explicit same-tab setup renewal uses separate memory-only proof
within one four-hour native-session bound; ordinary Shell authority remains unchanged.
Owner-approved 2026-10-25: ADR-013/164 admit a separate pending native record-preparation
handoff for exact Web activation, preserving HTTP authority and exclusive maintenance.
Owner-directed 2026-10-25: consolidate the private pre-release SQL histories into
fresh-install baselines, coordinated with ADR-001. Preserve completed schemas and
adapter receipt/uncertainty rules; existing development reset is a separate later action.
Implementation authorized; acceptance qualifies no engine, artifact or deployment.
Amends: ADR-001, ADR-002, ADR-010, ADR-013, ADR-016, ADR-040, ADR-042, ADR-074, ADR-121, ADR-122, ADR-126, ADR-134, ADR-143, ADR-150, ADR-156, ADR-158, ADR-161, ADR-162, ADR-164, ADR-171, ADR-172
Builds on ADR-003, ADR-173 and ADR-174.

## Admission Gate

- **Concrete pressure:** personal SQLite and server engines need equivalent Core behavior.
- **Durability:** startup trust, namespace, atomicity, migration and replacement authority.
- **Alternatives:** fixed adapters prevent replacement; feature activation creates a boot
  cycle; a second registry splits authority; deferral leaves no selection.
- **Novelty:** ADR-001 SQLite mechanics and ADR-013 feature migrations cannot authorize boot.
- **Stability:** independent of engine, driver and onboarding; PostgreSQL is a proving adapter.
- **Ownership:** Core owns logical rules, the selected adapter physical persistence,
  and host setup independent boot proof.

## Context

Storage opens before database-backed activation; one normalized instance DB replaces split stores.

## Decision

### Selection and trust before Core opens

SQLite remains bundled and selected by default. Independent Core owners and managed administrators
may select another admitted adapter; ADR-174 teammates select the service, not its DB credentials.
Fresh development homes need no importer; later schema/provider upgrades still require recovery.

Storage packages are trusted host infrastructure under an independent startup lifecycle, not
ordinary feature plugins. Inert discovery, verified artifacts and compatibility checks may be
reused; DB-backed activation cannot authorize opening that database. No generic pre-Core plugin
runtime or ambient DB handle follows. Bundled/packaged factories receive a verified revision,
destination and read-only credential resolver. The contract owns storage, probes, initialization and
maintenance. It does not consume private host bootstrap types or rediscover selection. Exposing its
types grants no feature-plugin activation, credential or maintenance authority. Setup selects an
exact provider artifact through bounded inert non-secret fields. Credential references and custody
remain host-owned. TLS verifies server identity using driver/system trust or exact imported public
CA bytes with a computed digest; private keys are rejected. Explicit personal TCP is limited to
literal loopback or localhost pinned to loopback. Managed/network destinations require TLS without
downgrade. Passwords remain ephemeral until explicit vault creation.

The minimal private bootstrap binding contains exact provider/contract, destination, credential
references, expected store identity and bounded setup/maintenance intent. It contains no
conversation, permission, feature settings or Job ledger. The DB cannot attest its opener; boot
credentials use an independent host vault path. Startup requires the selected compatible artifact
and namespace; failure means explicit recovery, never an empty SQLite fallback. Immutable
initialization and store identity survive artifact changes. Selection advances only through explicit
operator intent, checksummed forward migration and a canonical admission receipt. Interrupted
publication retains exact intent for settlement, never older-byte fallback or acceptance of
arbitrary installed bytes. Restoration alone advances history through the transition below without
rewriting initialization.

Personal maintenance excludes every supported local runtime and command through initialization,
shutdown and settlement; supervisor-only locking is insufficient. Managed maintenance retains
ADR-174's explicit drain and transaction barrier under its independent operator. Bounded native
vector provisioning below is the sole online exception, not application schema migration. These
cooperative boundaries do not isolate administrators with direct DB/filesystem authority.
Replacement requires controlled maintenance/restart, not hot switching or ordinary
disable/uninstall. Infrastructure packages need exact host admission/integrity checks, which do not
prove benign code or permit feature-plugin imports of private Core modules.

Initialization rejects foreign/incompatible Core namespaces subject to the engine cohosting rules below.
DB initialization and boot publication are not atomic: exact target intent and durable receipts
reconcile them without treating missing acknowledgement as abort.

Before the first public release, the five bundled adapters replace their private
migration histories with bounded, dependency-ordered final-schema baselines.
The baseline preserves tables, values, keys, indexes, executable guards and seed
rows while removing retired intermediate changes. Native statement receipts and
transactional or nontransactional DDL recovery retain their engine-owned rules.
This one-time cutover admits fresh stores only; it does not rewrite applied
receipts, upgrade old development stores, restore old backups across the cutover,
or authorize a data reset. The owner's current environment remains intact until
separately selected for reset. Subsequent baseline edits are forbidden after
cutover; future schema evolution uses new checksummed forward migrations.

Under ADR-162, one exact normal update action may delegate compatible admission for the already
selected provider, destination, namespace and store identity. Bind old and verified candidate
artifacts; determine forward-maintenance scope, compatibility and provider backup/recovery
prerequisites before replacing files. Existing maintenance exclusion and canonical admission
receipts still govern; routine compatible success needs no separate browser confirmation or Resume.
Different providers or destinations, destructive/incompatible or unknown migration, missing
maintenance authority and unavailable storage require guided recovery. No schema downgrade,
restoration or uncertain maintenance replay is delegated.

### Native-authenticated setup and boot credentials

Pre-Core setup uses a verified Shell and same-origin proxy under distinct temporary authority.
Explicit OS-user action issues a short-lived, process/home/Origin/purpose-bound one-use grant
redeemed into memory. Ordinary Shell access, binding renewal, braneID, loopback and CORS grant none;
ADR-042 handoff cannot inspect or mutate a home. Trusted composition fixes the home, admitted
providers and operations: inspection, preparation, initialization, reconciliation and maintenance.
Read-only probes use transient exact-reference credentials and write no vault, intent, selection or
DB state. Native custody lasts through a correlated content-free settlement; a pass never authorizes
creation or replaces creation-time checks. Authority verification precedes request-body parsing,
destination disclosure and credential resolution. Setup cannot select arbitrary code, SQL or another
home, enter ordinary Core/plugin/capability/account routes, and cannot be promoted into normal Shell
authority. No durable browser credential registry is created outside the selected Core database.

The owner-approved 2026-10-24 amendment replaces mandatory native relaunch after every setup
bearer expiry with explicit renewal by the already-authorized tab. Initial redemption may
release a separate memory-only renewal credential, bound to the same live native process,
home, generation, Origin and setup purpose, with an absolute four-hour limit from native
launch. Renewal atomically consumes that credential and replaces both it and the action bearer;
each action bearer lasts at most fifteen minutes and never exceeds the absolute limit.
The one-use launch grant remains valid for sixty seconds. An expired action bearer, ordinary
Shell access or a page URL alone cannot renew setup. Closing the native owner or continuing to
normal Core retires both credentials. Reloading or closing the tab loses renewal custody;
there is no persisted credential, automatic renewal or extension of the native-session limit.
A lost renewal reply permits no replay. The explicit Continue setup action clears entered
passwords and inspects current state; it never repeats a database, vault or maintenance action.
Already-dispatched work retains its existing independent settlement and uncertainty rules.

A real setup session expiring while its owner provisions a database supplies the concrete
pressure. The durable choice is finite delegated renewal within the original native authority.
Native relaunch on every expiry and an unauthenticated browser-to-native bridge are the
alternatives; the former interrupts setup and the latter expands trust unnecessarily. ADR-175
owns this boundary, with reciprocal ADR-162 metadata. This bounded amendment creates no new
ADR, companion, durable registry or retired identity. Its tradeoff is longer in-memory setup
renewal custody in the already-authorized tab, bounded by the original native session.

Each vault-creation attempt reserves unique host-generated `os:` references and a bounded non-secret
intent binding reference, role and ownership before effects. Creation cannot replace an existing
item; reads and cleanup reject ambiguous or foreign custody. Existing operator-provisioned
references are never owned cleanup targets, and ordinary vault upserts remain unchanged. Passwords
and derivatives stay in transient input/vault: no hashes, lengths, credential-bearing DSNs or
secret-derived idempotency values enter durable records, logs or responses. There is no HTTP secret
read, generic vault access, plaintext fallback or ID prerequisite. Vault custody does not isolate
arbitrary same-user code or administrators.

Vault and database publication are not atomic. Durable entry precedes each possible vault effect;
uncertain writes need exact owned readback, never automatic replay. Absence alone does not prove an
uncertain write never happened. Durable adoption precedes initialization dispatch/publication and
retains credentials through interruption or unavailable storage. Explicit orphan cleanup requires
never-adopted ownership, no live writer and no staged/current reference; it retains uncertainty.
Abandonment cannot erase unresolved custody or reuse its references, permits no later adoption and
waits for live owners. Bounded retention fails closed rather than evicting unresolved records.
Canonical initialization/admission binds credential selection once Core is ready; bootstrap custody
is no second event/permission/Job ledger.

Setup precedes normal admission and holds full maintenance exclusion until settled or retained for
recovery, including ADR-174's managed operator/drain barrier. Expiry, browser closure and HTTP
cancellation do not cancel or release an already-dispatched native operation. Normal Core needs
settled selection, ended setup and fresh Shell authority. Setup recovery does not admit a foreign
database or define a restored-history transition.

### A coherent persistence session, not a driver handle

Preserve domain/store ports; add contracts only for real consumers or security invariants. Replace
coherent sessions with their repositories, transactions and snapshots; foreign-session/namespace
stores cannot participate. Core owns logical invariants. Adapters own drivers, schema, queries,
types, indexes, locks, isolation and migrations. Normalize stable facts with explicit derived
projections; generic JSON/EAV is not portability. Engine-specific SQLite types remain appropriate
inside its adapter. Observable behavior, not SQL dialect, must be equivalent.

Every admitted adapter preserves:

- atomic canonical events, participating projections/current registries and
  command receipts, including exact affected-row and compare-and-set semantics;
- database-enforced append-only ledger behavior within the declared trust model;
- a committed event prefix: observing head H cannot be followed by a newly
  visible committed event at sequence less than or equal to H;
- coherent multi-query snapshots, exact scope/identity comparison and authority
  revision checks, with finite session/lock bounds and cleaned connection reuse;
- explicit committed, confirmed-aborted and unknown outcomes, with no automatic
  mutation retry after uncertain commit or possible external effect;
- exact store/namespace/history identity and invalidation after recognized
  history replacement, without claiming a copied UUID detects every rollback;
- checksummed schema history and recoverable interrupted migration under
  ADR-174's maintenance/transaction handoff for managed deployments.

Sequence allocation alone is not commit order. The initial server-engine profile serializes Core
write transactions with database-enforced exclusion acquired before authoritative reads and held
through commit. This conservatively preserves current semantics; scalable concurrent writers require
separate evidence and an explicit semantic decision if these guarantees change. No transaction spans
a model, network, computer or other external effect.

### Bounded online native vector provisioning

Explicit embedding/indexing configuration may prepare native storage/indexes online through the
selected trusted adapter's closed port and separate operator credential. Ordinary runtime
credentials retain no DDL authority; feature plugins receive no credentials, SQL executor,
caller-chosen object names or DDL callback. Queries, discovery and ordinary activation cannot
provision vector objects.

Bind verified instance/history, exact space, owner/generation and admitted index specification. The
space includes model/revision, preprocessing, normalization and metric; equal dimensions are
insufficient. Known dimensions/representation drive adapter-chosen identifiers and native
variable-width storage with scoped indexes or fixed-width child tables. Native FKs preserve
source/version/generation integrity. No canonical application table may be altered by this
operation.

Job/event intent and normalized adapter records persist in the selected DB, with one maintenance
owner per object set. DDL is separate from content publication transactions. Uncertain outcomes
require reconciliation of retained intent with exact native catalog definitions; existence or lease
expiry alone proves no success or replay authority. General migrations/replacement/restoration still
exclude all work, including online provisioning; recovery includes dynamically created objects and
unresolved provisioning intent.

Provisioning changes no model/receipt/promotion authority. Existing promoted generations stay usable
while replacement is prepared. Retirement waits for query/writer custody and preserves uncertainty.
An incompatible model selection does not itself authorize re-embedding old data.

Validate engine/version/edition, extensions, dimensions, metric, algorithm and resources before
dispatch. Unsupported pairings fail visibly: no private DB, truncation, silent precision/algorithm
change or unbounded exact-search fallback. ADR-161's pure planner consumes bounded host-validated
capabilities and seals chosen index semantics in its descriptor. It receives no database or
maintenance authority. This narrow exception avoids shutdown per model while retaining separate DDL
authority; the cost is adapter catalog reconciliation and custody. It admits no extension, preview
feature, engine profile or release by itself.

### Controlled preparation of plugin-declared record schemas

ADR-013 requires selected-adapter preparation or verification of exact ADR-150 fields, children
and keys before activation succeeds, binding instance/history, artifact, declaration and compiler.
No plugin SQL is admitted. Discovery stays inert; ordinary record sessions perform DML only.
Separate operator authority and exclusive maintenance apply, not the online vector exception.
Active work postpones preparation; a managed operator may prepare the same schema before activation.
CLI and Web consumers share these readiness rules with distinct custody orchestration. Supervised
Web activation may admit ADR-164's separate pending native preparation handoff, not activation success.
It first reserves idle admission; only the initiating HTTP response is exempt from settlement.
After response handling and proven shutdown release shared runtime custody, the supported native
owner acquires exclusive maintenance and revalidates the exact instance/history, plugin
source/artifact/declarations and preserved HTTP actor/Origin authority. It invokes the shared adapter
preparation and activation rules once; CLI authority is never substituted. Unsupported Web refuses
before effects with an actionable maintenance path. Only durable activation outcome and verified
new-runtime correspondence establish success; ambiguous outcomes never authorize automatic retry.
Normalized intent, expected catalog objects and outcomes remain in the selected DB. Partial DDL requires
exact native catalog reconciliation before retry; object existence or expiry proves neither completion nor replay
authority. Historical declarations/tables survive uninstall; recovery inventory and mutation guards
retain exact objects and unresolved intent, and a broad name prefix is not admission proof.
Native fields/keys commit with canonical content, graph, events, current projection and idempotency.
Per-declaration schema custody and deferred activation replace runtime DDL; no plugin-controlled restart,
generic DDL, private fallback or shared JSON/EAV writer follows.

### Same-deployment restoration

Restore targets the same selected provider, destination and immutable store identity, under managed
ADR-174 maintenance or the personal instance's native owner. Personal backup/recovery does not
enroll a managed service. Transfer, cloning, schema downgrade and missing-tail disaster recovery are
excluded. A protected admission anchor lives outside both the selected database and restored home
payload; it retains bounded restore custody, not business data; missing/conflicting state cannot be
reconstructed from the candidate database.

Capture requires settled work and retained exclusive maintenance custody. The adapter owns native
exclusion, coherent database export and schema/archive validation through typed infrastructure
ports. Separately capture referenced physical files and required non-secret configuration; bind all
domains, exact selection/history and digests in the backup manifest. A database utility exit or
home-only copy is insufficient. External plugin databases and vault/independent trust custody retain
their declared separate scope.

Explicit restoration closes admission and binds exact backup, tail, target history and cutoff.
Capture the complete current tail, including ADR-143 deletion exclusions; unavailable tail keeps
recovery closed. Review newer/unresolved work without declaring effects undone. Verify database,
object and configuration domains; restoration must not rewind a cohosted ID namespace. Append a
canonical history transition retaining the original initialization, backup provenance and
review/disposition references, then matching external anchor and boot admission. Runtime requires
all three to agree. An uncertain restore stays closed; exact intent/ receipt readback settles
acknowledgement without repeating replacement or minting a new history. READY in the anchor alone is
insufficient. Failed publication permits no rollback; ADR-173 reconfirmation remains required. Old
queued work, routing and schedule receipts grant no replay; resuming a schedule captures new intent.

Earlier backups are admissible only through a trusted adapter-declared exact forward recovery
route to the selected artifact/schema. Validate immutable source bytes, retained manifest and
historical catalog against adapter-owned declarations, never archive-supplied executable SQL.
Typed ports bind source/prepared fingerprints, transformations and retained current admission.
Native preparation uses recovery workspace under exclusive maintenance, not a second instance
store. The canonical restore receipt binds this provenance without fabricated admission events
or renumbered history. Preserve the current provider, destination, namespace, store identity and
admitted revision; no application/schema downgrade follows. Unknown or destructive routes fail
before replacement; partial transformation retains explicit recovery custody without blind retry.

This does not detect every out-of-band same-history rollback or joint replay of anchor and DB.
Ordinary maintenance does not advance history; native setup alone cannot authorize restoration.
An exact normal update may capture its recovery point, but restoration requires a separate owner
action. Its exact schema/artifact recovery route must be demonstrated before satisfying an update
prerequisite. Retained executables alone are insufficient. Forward recovery replaces exact-revision
only restoration; its cost is adapter-owned historical catalogs and tested transformations.

### Engine and storage-owner independence

Each engine needs version, transaction, ordering, namespace, recovery and migration conformance;
connectivity, shared SQL syntax and transactional multi-statement DDL are insufficient assumptions.

SQL Server requires one dedicated database per Core instance. ID and unrelated applications use
separate databases, optionally on the same server. Native whole-database backup/restore replaces
schema-scoped reconstruction. Separately provisioned maintenance authority covers only that database
and its explicit recovery workspace; runtime gains no DDL/backup authority, and Branespace grants
no server-wide create/restore privileges. Other engines may cohost ID/Core only with separately owned
namespaces, credentials, privileges and migration histories; table prefixes alone are not isolation.
ID retains its own adapter; Core support does not prove ID engine support. OIDC remains the boundary,
without cross-owner SQL joins, foreign keys or transactions.

SQL Server native media uses a DBA-provisioned directory shared by the Core OS account and
SQL Server service, plus their existing system administrators. Explicit host-local and server-local
paths bind the same directory; admitted group/SID metadata is non-secret configuration. Branespace
creates no sharing service, mount, login or broad SQL privilege. The adapter verifies the configured
access profile and exact operation-file custody; it refuses links, unexpected objects or broader
access rather than repairing an existing directory. Missing admission blocks required backup before
update replacement; row-by-row reconstruction is not a fallback.

Native media is temporary recovery material, not a second instance store. Stream it in bounded chunks
into the owner's private archive, with no whole-file memory load or arbitrary file-size ceiling.
The final archive and independent recovery anchor retain Core-only custody. Native checksums and
instance/history/schema validation remain necessary; file access alone is not recovery proof.
Unknown native outcomes retain their exact media and operation records without automatic replay.
The tradeoff is administrator-provisioned shared storage for native whole-database recovery; custom
row reconstruction and a Core-created transfer service are rejected. This bounded exception changes
only native-media custody, not runtime SQL privileges, restoration authority or release qualification.

### One instance database and a separate file store

One selected database holds all instance-owned relational data: message bodies, structured business
documents, Memory propositions/revisions, embedding vectors, index generations, tombstones,
operation receipts, checkpoints and migration records. SQLite selection uses one instance database
too. Plugin-private means logical ownership and scoped access, not a second database. This replaces
separate-database custody in ADR-013/121/156/158/161 and filesystem structured-content placement in
ADR-150. The selected adapter owns native schema, constraints, transactions and vector
persistence/search through bounded owner contracts; plugins retain field meaning, retention, ranking
and behavior. Physical co-location grants no raw Core SQL, cross-plugin read or generic shared
writer. Legacy private-SQL facets must not be retargeted at Core. Native source/version, space,
history and generation integrity is required; current authorization, deletion and projection
freshness checks remain necessary. Co-location neither merges transactions nor changes
model-dispatch, receipt, promotion or uncertain-outcome state machines.

PDFs, images, videos, uploads and generated file bytes remain in a dedicated file store, with
identities, metadata, relationships and lifecycle in the database. Current local directories may
later have a separately selected remote implementation. File/DB effects still require
reconciliation; no large-file BLOB or cloud implementation follows.

Instance-owned relational models use at least third normal form (3NF), with explicit candidate keys,
typed relationships, foreign keys, uniqueness and domain constraints, equivalently enforced across
the five engines. Independent entities and relationships cannot hide in serialized documents or
generic key/value substitutes. Owner contracts still govern authority/effects; SQL custody moves no
feature behavior. Immutable event envelopes, exact encodings and genuinely opaque values may retain
their contracted representation. Such encodings do not replace relational entities or referential
integrity. Durable events remain canonical and normalized projections remain rebuildable. Every
deliberate denormalization names canonical inputs and rebuild semantics; JSON columns alone prove no
correction. Each owner's fields, keys and relationships need review.

Bootstrap bindings, vaults, device keys, executables, locks and rebuildable caches retain separate
infrastructure custody, with no hidden application record or effect ledger. Plugins may optionally
use an external database of their choice for separately owned data. The single-database rule governs
Branespace-managed state, not every plugin integration. External owner, connection and data location
must be explicit under the applicable capability/connection contract; secrets remain references and
effects require policy. Core selection neither dictates that external engine nor grants access,
selects its business authority, mirrors data or authorizes additional model disclosure. ADR-154
keeps record-authority switching separate, without hidden mirrors, fallback or cross-owner
transactions. Calling managed state external cannot evade selected custody. External schema
management remains its owner's responsibility; no external DDL or generic DB facade is granted here.

Each adapter proves its version/features; unavailable storage or vector support never permits a
hidden SQLite fallback. Fresh databases and a dev reset when ready are approved. Legacy split-store
import, compatibility shims and preservation of the old development data are not requirements; no
other deployment may be wiped. Current-version backup/restore preserves identities, exact vectors,
tombstones and uncertainty and does not replay or re-embed work. Backup identifies database, files
and independent trust custody; recognized restored history stays fenced. Approval does not claim
existing split stores conform.

### Package boundary and precedence

The kernel owns engine-neutral primitives, ports and rules; application composition selects
providers. Native DB code stays in `branespace.data_layer` or an explicitly admitted infrastructure
provider, never kernel, surfaces or bootstrap. Bootstrap contains only narrow
setup/binding/credential mechanisms, not provider integrations.

- ADR-001's plain SQL, `BEGIN IMMEDIATE` and atomic forward migrations remain SQLite
  mechanics; other adapters own checksummed forward migration/recovery, without assumed DDL rollback.
- ADR-002's canonical append-only events are storage-independent. SQLite triggers
  remain valid; other adapters enforce equivalent append-only and committed-prefix semantics.
- ADR-010 grants persist through the selected adapter. Local authority, exact tuple,
  lifecycle, CLI-only generic mutation, registered risk and fixed recovery remain unchanged.
- ADR-013 confines ordinary plugin changes to their logically owned data through
  admitted storage contracts. Infrastructure owns native migrations; plugin SQL gains
  no access to shared Core or other-plugin tables.
- ADR-016 retains normal feature activation/loading. Exact admitted startup storage
  uses its separate pre-Core lifecycle and cannot be disabled through feature activation.
- ADR-143 known deletion exclusions survive recognized restoration; old-history
  cleanup requires separate current-history admission by its existing owner.

## Consequences

One canonical Core store requires conformant engines, recoverable startup and explicit operator authority.
