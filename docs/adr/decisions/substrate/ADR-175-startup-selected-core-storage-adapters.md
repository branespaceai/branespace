# ADR-175: Startup-Selected Core Storage Adapters

Date: 2026-10-05

## Status

Accepted
Owner-approved 2026-10-05 amendments preserve initialization identity during
replacement, add distinct native-authenticated OS-vault setup and same-deployment
restoration with ADR-173/174. Ordinary Shell, vault upserts and DB-backed onboarding
retain their authority; maintenance excludes runtime admission.
Clarified on 2026-10-09: ADR-010 grants, ADR-121 Core Memory Job custody and
ADR-122 direct computer execution use selected Core persistence. Existing private
corpus custody, authority, lifecycle, effect ordering, exact reservation readback
and uncertainty rules remain unchanged.
Clarified on 2026-10-10: startup factories and inert setup fields use admitted
infrastructure; host bootstrap, exact selection and credential custody stay private.
Clarified on 2026-10-12: native setup inspection may exercise the selected
adapter's credential probe with transient input before vault creation.
Amended on 2026-10-12 by owner approval: explicit personal loopback TCP;
verified TLS otherwise, with normal driver trust or an imported public CA.
Owner-directed 2026-10-16 amendment: one selected database, at least 3NF, holds all
instance relational data including plugin content/vectors; physical files remain
separate and logical ownership is unchanged. Fresh databases and a dev reset
replace backward compatibility/import work; JSON columns alone are insufficient.
Amended in place on 2026-10-17 with owner approval, coordinated with ADR-161:
bounded online provisioning of adapter-owned native vector objects uses separate
operator authority; ordinary runtime DDL and general online migrations remain forbidden.
Owner authorized implementation on 2026-10-05. Acceptance qualifies no engine, artifact or deployment.
Amends: ADR-001, ADR-002, ADR-010, ADR-013, ADR-016, ADR-040, ADR-042, ADR-074, ADR-121, ADR-122, ADR-126, ADR-143, ADR-150, ADR-156, ADR-158, ADR-161, ADR-162
Builds on ADR-003, ADR-173 and ADR-174.

## Admission Gate

- **Concrete pressure:** personal SQLite and enterprise server databases must
  implement the same Core behavior without hard-coding SQLite composition.
- **Durability:** choosing Core persistence establishes startup trust, namespace
  identity, atomicity, migration ownership and provider replacement authority.
- **Alternatives:** distribution-fixed adapters block independent replacement;
  ordinary DB-backed plugin activation creates a bootstrap cycle; retaining a
  second local Core registry splits authority; deferral leaves no selection.
- **Novelty:** ADR-001 owns SQLite migration mechanics and ADR-013 owns ordinary
  plugin-private migrations. Neither can authorize code needed before Core opens.
- **Stability:** the choice applies independently of engine, driver and onboarding
  presentation. PostgreSQL is a proving implementation, not architecture.
- **Ownership:** Core owns logical invariants; one selected trusted infrastructure
  adapter owns physical persistence; host setup owns its independent boot proof.

## Context

Storage must open before database-backed activation. The owner requires all instance
relational data in one normalized database, correcting existing split stores.

## Decision

### Selection and trust before Core opens

SQLite remains bundled and selected by default. Independent Core owners and
managed administrators may select another admitted adapter; ADR-174 teammates
select the service, not its DB credentials. Fresh development homes need no
importer; future schema/provider upgrades still require recovery semantics.

Storage packages are trusted host infrastructure under an independent startup
lifecycle, not ordinary feature plugins. Inert discovery, verified artifacts and
compatibility checks may be reused; DB-backed activation cannot authorize opening
that database. No generic pre-Core plugin runtime or ambient DB handle follows.
Bundled/packaged factories receive a verified revision, destination and read-only
credential resolver. The contract owns storage, probes, initialization and maintenance.
It does not consume private host bootstrap types or rediscover selection.
Exposing its types grants no feature-plugin activation, credential or maintenance authority.
Setup selects an exact provider artifact through bounded inert non-secret fields.
Credential references and custody remain host-owned. TLS verifies server identity
using driver/system trust or exact imported public CA bytes with a computed digest;
private keys are rejected. Explicit personal TCP is limited to literal loopback or
localhost pinned to loopback. Managed/network destinations require TLS without
downgrade. Passwords remain ephemeral until explicit vault creation.

The minimal private bootstrap binding contains exact provider/contract, destination,
credential references, expected store identity and bounded setup/maintenance intent.
It contains no conversation, permission, feature settings or Job ledger. The DB
cannot attest its opener; boot credentials use an independent host vault path.
Startup requires the selected compatible artifact and namespace; failure means
explicit recovery, never an empty SQLite fallback. Immutable initialization and
store identity survive artifact changes. Selection advances only through explicit
operator intent, checksummed forward migration and a canonical admission receipt.
Interrupted publication retains exact intent for settlement, never older-byte
fallback or acceptance of arbitrary installed bytes. Restoration alone advances
history through the transition below without rewriting initialization.

Personal maintenance excludes every supported local runtime and command through
initialization, shutdown and settlement; supervisor-only locking is insufficient.
Managed maintenance retains ADR-174's independent operator, drain and transaction
barrier. Bounded native vector provisioning below is the sole online exception,
not application schema migration. These cooperative boundaries do not isolate
administrators with direct DB/filesystem authority. Replacement requires controlled
maintenance/restart, not hot switching or ordinary disable/uninstall. Infrastructure
packages need exact host admission/integrity checks, which do not prove benign code
or permit feature-plugin imports of private Core modules.

Initialization rejects foreign/incompatible Core namespaces; a separate populated
ID namespace is not itself a conflict. DB initialization and boot publication are
not atomic: exact target intent and durable receipts reconcile them without treating
missing acknowledgement as abort.

### Native-authenticated setup and boot credentials

Pre-Core setup uses a verified Shell and same-origin proxy under distinct temporary
authority. Explicit OS-user action issues a short-lived, process/home/Origin/purpose-bound
one-use grant redeemed into memory. Ordinary Shell access, binding renewal, braneID,
loopback and CORS grant none; ADR-042 handoff cannot inspect or mutate a home.
Trusted composition fixes the home, admitted providers and operations: inspection,
preparation, initialization, reconciliation and maintenance. Read-only probes use
transient exact-reference credentials and write no vault, intent, selection or DB
state. Native custody lasts through a correlated content-free settlement; a pass
never authorizes creation or replaces creation-time checks.
Authority verification precedes request-body parsing, destination disclosure and
credential resolution. Setup cannot select arbitrary code, SQL or another home,
enter ordinary Core/plugin/capability/account routes, and cannot be promoted into
normal Shell authority. No durable browser credential registry is created outside
the selected Core database.

Each vault-creation attempt reserves unique host-generated `os:` references and
a bounded non-secret intent binding reference, role and ownership before effects.
Creation cannot replace an existing item; reads and cleanup reject ambiguous or
foreign custody. Existing operator-provisioned references are never owned cleanup
targets, and ordinary vault upserts remain unchanged. Passwords and derivatives
stay in transient input/vault: no hashes, lengths, credential-bearing DSNs or
secret-derived idempotency values enter durable records, logs or responses. There
is no HTTP secret read, generic vault access, plaintext fallback or ID prerequisite.
Vault custody does not isolate arbitrary same-user code or administrators.

Vault and database publication are not atomic. Durable entry precedes each possible
vault effect; uncertain writes need exact owned readback, never automatic replay.
Absence alone does not prove an uncertain write never happened. Durable adoption
precedes initialization dispatch/publication and retains credentials through
interruption or unavailable storage. Explicit orphan cleanup requires never-adopted
ownership, no live writer and no staged/current reference; it retains uncertainty.
Abandonment cannot erase unresolved custody or reuse its references, permits no
later adoption and waits for live owners. Bounded retention fails closed rather
than evicting unresolved records. Canonical initialization/admission binds credential
selection once Core is ready; bootstrap custody is no second event/permission/Job ledger.

Setup precedes normal admission and holds full maintenance exclusion until settled
or retained for recovery, including ADR-174's managed operator/drain barrier.
Expiry, browser closure and HTTP cancellation do not cancel or release an
already-dispatched native operation. Normal Core needs settled selection, ended
setup and fresh Shell authority. Setup recovery does not admit a foreign database
or define a restored-history transition.

### A coherent persistence session, not a driver handle

Preserve domain/store ports; add contracts only for real consumers or security
invariants. Replace coherent sessions with their repositories, transactions and
snapshots; foreign-session/namespace stores cannot participate. Core owns logical
invariants. Adapters own drivers, schema, queries, types, indexes, locks, isolation
and migrations. Normalize stable facts with explicit derived projections; generic
JSON/EAV is not portability. Engine-specific SQLite types remain appropriate inside
its adapter. Observable behavior, not SQL dialect, must be equivalent.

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

Sequence allocation alone is not commit order. The initial server-engine profile
serializes Core write transactions with database-enforced exclusion acquired
before authoritative reads and held through commit. This conservatively preserves
current semantics; scalable concurrent writers require separate evidence and an
explicit semantic decision if these guarantees change. No transaction spans a
model, network, computer or other external effect.

### Bounded online native vector provisioning

Explicit embedding/indexing configuration may prepare native storage/indexes online
through the selected trusted adapter's closed port and separate operator credential.
Ordinary runtime credentials retain no DDL authority; feature plugins receive no
credentials, SQL executor, caller-chosen object names or DDL callback.
Queries, discovery and ordinary activation cannot provision vector objects.

Bind verified instance/history, exact space, owner/generation and admitted index
specification. The space includes model/revision, preprocessing, normalization and
metric; equal dimensions are insufficient. Known dimensions/representation drive
adapter-chosen identifiers and native variable-width storage with scoped indexes
or fixed-width child tables. Native FKs preserve source/version/generation integrity.
No canonical application table may be altered by this operation.

Job/event intent and normalized adapter records persist in the selected DB, with
one maintenance owner per object set. DDL is separate from content publication
transactions. Uncertain outcomes require reconciliation of retained intent with exact native
catalog definitions; existence or lease expiry alone proves no success or replay authority.
General migrations/replacement/restoration still exclude all work, including online
provisioning; recovery includes dynamically created objects and unresolved provisioning intent.

Provisioning changes no model/receipt/promotion authority. Existing promoted generations stay usable
while replacement is prepared. Retirement waits for query/writer custody and preserves uncertainty.
An incompatible model selection does not itself authorize re-embedding old data.

Validate engine/version/edition, extensions, dimensions, metric, algorithm and resources
before dispatch. Unsupported pairings fail visibly: no private DB, truncation,
silent precision/algorithm change or unbounded exact-search fallback. ADR-161's pure
planner consumes bounded host-validated capabilities and seals chosen index semantics
in its descriptor. It receives no database or maintenance authority.
This narrow exception avoids shutdown per model while retaining separate DDL authority;
the cost is adapter catalog reconciliation and custody. It admits no extension,
preview feature, engine profile or release by itself.

### Same-deployment restoration

Restore initially targets the same managed deployment with a new current history;
transfer, cloning and missing-tail disaster recovery are excluded. A protected
admission anchor lives outside both the selected database and restored home payload.
It is bounded restore custody; missing/conflicting state cannot be reconstructed
from the candidate database. Independent maintenance closes admission under
ADR-174 before replacement, binding exact backup, tail, target history and cutoff.
Capture the complete current tail, including ADR-143 deletion exclusions, under
that barrier; unavailable tail keeps recovery closed. Review newer/unresolved work
without declaring effects undone. Verify Core database, object and configuration
domains; restoration must not rewind a cohosted ID namespace.

Append a canonical history transition retaining the original initialization,
backup provenance and review/disposition references, then matching external anchor
and boot admission. Runtime requires all three to agree. An uncertain restore stays
closed; exact intent/receipt readback settles acknowledgements without repeating
replacement or minting a new history. READY in the anchor alone is insufficient.
Failed publication authorizes no rollback; ADR-173 reconfirmation remains required.
This does not detect every out-of-band same-history rollback or joint replay of
anchor and DB. Ordinary maintenance does not advance history; native pre-Core
setup authority alone cannot authorize restoration.

### Engine and storage-owner independence

SQLite, PostgreSQL, Oracle, SQL Server and MySQL each need demonstrated version,
transaction, ordering, namespace, recovery and migration conformance before
production eligibility. Driver connectivity is insufficient; shared SQL syntax
and transactional multi-statement DDL are not assumed.

ID and Core may cohost in one physical database only with separately owned
namespaces, credentials, privileges and migration histories. The engine maps
those boundaries to its schema/database/user facilities. Table-name prefixes
alone are not isolation. ID retains its own authentication storage implementation;
Core adapter support does not prove ID supports the same engine. OIDC remains the
application boundary, without cross-owner SQL joins, foreign keys or transactions.

### One instance database and a separate file store

One selected database holds all instance-owned relational data. This includes
message bodies, structured business documents, Memory propositions and revisions,
embedding vectors, index generations, tombstones, operation receipts, checkpoints
and plugin migration records. SQLite selection uses one instance database too.
Plugin-private means logical ownership and scoped access, not a second database.
This replaces the former separate-database allowance in ADR-013/121/156/158/161
and the filesystem-only placement of structured content under ADR-150.

The selected storage adapter owns native schema, constraints, transactions and
vector persistence/search implementation through bounded owner contracts. Feature
plugins retain their schemas' meaning, retention, ranking and business behavior.
Physical co-location grants no raw Core SQL, cross-plugin read or generic shared
writer. Legacy private-SQL facets must not simply be retargeted at the Core DB.
Same-database source/version, space, history and generation references require
enforced integrity; current authorization, deletion and projection freshness
checks remain necessary. Co-location alone neither merges transactions nor changes
the existing model-dispatch, receipt, promotion or uncertain-outcome state machines.

PDFs, images, videos, uploads and generated file bytes remain in a dedicated file
store, with identities, metadata, relationships and lifecycle in the database.
Local directories are the current implementation; a separately selected remote
file store may implement the same boundary later. File publication/deletion and
DB commits still need explicit reconciliation. No large-file BLOB requirement or
cloud file-store implementation follows from this amendment.

Instance-owned relational models use at least third normal form (3NF), with
explicit candidate keys, typed relationships, foreign keys, uniqueness and
domain constraints. Repeated entities and independently meaningful relationships
must not be hidden in a serialized document or a generic key/value substitute.
Native adapters enforce equivalent integrity across all five supported engines.
Owner contracts still govern authorization and effects; SQL custody does not
move feature behavior or policy into Core.

Immutable event envelopes, exact content encodings and genuinely opaque values
may retain their representation inside the selected database when required by
their contract. Such encodings do not replace relational entities or referential
integrity. Durable events remain canonical and normalized projections remain
rebuildable; a projection is not a competing source of truth. Any deliberate
denormalized projection must name its canonical inputs and rebuild semantics.
Storing JSON bytes in a column is not evidence that the relational modeling
requirement is finished. The correction includes a field/key/relationship review
of each owner.

Bootstrap bindings, credentials/vaults, native device keys, executables, locks and
rebuildable caches remain explicit separate infrastructure custody. They must not
hide an application record or effect ledger. An explicitly selected external
business authority or integration keeps its own data; ordinary database selection
does not select one, mirror it or authorize additional model disclosure.

Each adapter must establish its version and required feature eligibility. Missing
vector support or an unavailable selected database never permits a hidden SQLite
fallback. The current pre-release correction targets fresh databases; the owner
has authorized resetting the existing development environment when its replacement
is ready. Legacy split-store import, compatibility shims and preservation of the
old development data are not requirements of this correction. Do not infer that
this reset authorizes wiping any other deployment. Current-version backup/restore
preserves identities, exact vectors, tombstones and uncertain effects and does not
replay or re-embed work.
Backup/restore identifies database, physical files and independent trust custody;
recognized restored history remains fenced. This decision authorizes correction,
not a claim that existing split-store installations already conform.

### Package boundary and precedence

The kernel contains engine-neutral primitives, ports and rules. Application
composition selects providers. Concrete DB code stays in `branespace.data_layer`
for bundled adapters or in an explicitly admitted infrastructure provider's own
storage implementation. It does not move into kernel, inbound surfaces or
bootstrap. Bootstrap contains only narrow setup/binding/credential mechanisms;
it does not become the home of provider-specific integrations.

- ADR-001's plain SQL, `BEGIN IMMEDIATE`, forward-only atomic migration rules
  remain the SQLite implementation contract. Other adapters provide their own
  checksummed forward migration/recovery mechanics, never assumed DDL rollback.
- ADR-002's canonical append-only events are storage-independent; SQLite's
  triggers remain valid concrete enforcement. Other providers must enforce the
  same append-only and committed-prefix semantics within their trust model.
- ADR-010 explicit grants are canonical Core policy persisted by the selected
  admitted adapter. Its local authority, exact tuple and lifecycle, CLI-only
  generic mutation, registered risk source and fixed recovery remain unchanged.
- ADR-013 confines ordinary plugin changes to their logically owned data through
  admitted storage contracts. Infrastructure migrations own native DB changes;
  ordinary plugin SQL gains no access to shared Core or other-plugin tables.
- ADR-016's normal DB-backed activation/loading lifecycle remains unchanged for
  feature plugins. Exact host-admitted startup storage code uses the separate
  pre-Core lifecycle above and cannot be disabled through ordinary activation.
- ADR-143 known deletion exclusions survive recognized restoration; old-history
  cleanup requires separate current-history admission by its existing owner.

## Consequences

One selected Core store remains canonical. Replaceable engines require conformance,
recoverable startup and privileged admission; no universal SQL framework follows.
