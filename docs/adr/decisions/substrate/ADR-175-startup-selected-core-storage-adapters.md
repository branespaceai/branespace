# ADR-175: Startup-Selected Core Storage Adapters

Date: 2026-10-05

## Status

Accepted
Clarified on 2026-10-05: explicit provider replacement preserves immutable
initialization identity and excludes runtime admission through maintenance.
Amended in place on 2026-10-05 for owner-selected OS-vault password entry through
distinct native-authenticated pre-Core setup. Ordinary Shell authority, secret
upserts and database-backed connection onboarding remain unchanged.
Amended in place on 2026-10-05 for owner-approved same-deployment restoration,
coordinated with ADR-173 authority reconfirmation and ADR-174 retained custody.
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
Amended on 2026-10-16 by explicit owner instruction: one selected database holds
all instance-owned relational data, including plugin-private content and vectors;
physical files retain separate file-store custody. Logical ownership is unchanged.
Clarified on 2026-10-16 by the owner: instance-owned relational models must be
normalized to at least third normal form (3NF); moving JSON files into database
columns alone does not establish a correct relational model.
Amended in place on 2026-10-16 by the owner: this pre-release correction targets
fresh databases and a reset development environment. Legacy split-store import
and backward compatibility are explicitly out of scope.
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

The selected adapter must open the instance before database-backed feature
activation can run. Its custody therefore needs independent infrastructure
admission. Database choice must also cover every instance-owned relational
record, including feature-private state, with consistent ownership and recovery.
The split-store implementation and unconstrained serialized references fail that
expectation; the owner has directed a normalized, single-database correction for
fresh development instances while retaining a separate physical file store.

## Decision

### Selection and trust before Core opens

SQLite remains bundled and selected by default. A new independent Core or a
managed-service administrator may select another admitted Core storage adapter.
Teammates joining ADR-174's service select that service, not its DB credentials.
This work does not require migration of existing development homes. Future
schema/provider upgrades still require explicit recovery semantics.

Storage implementations may use plugin packaging under a distinct startup
infrastructure lifecycle. They are trusted host code with access to selected Core
storage, not sandboxed feature plugins or ordinary capability providers. Reuse
inert metadata, artifact verification and compatibility machinery without making
database-backed activation the authority for opening that same database. No
general pre-Core plugin runtime, marketplace or ambient plugin DB handle follows.

Bundled and packaged factories receive a host-verified revision, destination and
read-only credential resolver; their ports own storage, credential probing,
initialization and maintenance. It does not consume private host bootstrap types
or rediscover selection. Exposing its types grants no feature-plugin activation,
credential or maintenance authority.
Setup selects an exact provider artifact; bounded inert adapter field declarations
describe non-secret input. Credential references and custody remain host-owned.
Database TLS verifies server identity using driver/system trust by default.
An optional bounded public CA import binds exact certificate bytes; its digest
is computed, never user-entered. Private keys are rejected. Personal owners may
explicitly select TCP only for literal loopback or localhost pinned to loopback;
managed services and network hosts require TLS, with no automatic downgrade.
Inert setup declarations may describe bounded choices and optional certificate
inputs. Passwords remain ephemeral until the explicit vault-creation action.

Trusted local provisioning records a minimal private bootstrap binding outside
the selected database: exact admitted provider artifact and contract identity,
non-secret destination/namespace, credential references, expected store identity
and bounded initialization/maintenance intent. It contains no conversation,
permission, feature settings or job ledger. The selected database cannot attest
the provider that opens it. Boot credentials resolve through a narrow host-owned
vault path independent of Core connection tables; secrets are not settings.

Core startup opens only the selected compatible provider and expected namespace.
Failure enters explicit storage recovery, never an empty SQLite fallback.
The immutable initialization identity and initial receipt identify the target;
they do not change when the admitted provider artifact changes. Current provider
selection advances through an explicit operator intent and a canonical admission
receipt after checksummed forward migration. Runtime admission checks that exact
selection. Interrupted publication retains the exact target intent for verified
settlement; it does not authorize reverting to older provider bytes or silently
accepting whichever artifact happens to be installed.
Recognized restoration advances current history only through the transition below;
it never rewrites the original initialization fact or changes the stable store ID.

Personal maintenance excludes every supported local runtime and command for its
complete operation, including initialization and shutdown custody. A supervisor
lock that excludes only other supervisors is insufficient. Managed namespaces
retain ADR-174's explicit drain and transaction barrier; a personal maintenance
entrypoint cannot bypass them. These are cooperative trusted-process boundaries,
not isolation from an administrator with direct database or filesystem authority.

Provider replacement is controlled maintenance/restart, not hot switching or an
ordinary disable/uninstall. Package admission and integrity are explicit; they
do not prove benign code. External infrastructure packaging needs its own exact
host contract and integrity checks before being admitted; this decision does not
grant ordinary plugins unrestricted imports of private Core modules.

Initialization rejects foreign or incompatible Core namespaces. A populated ID
namespace alongside an empty Core namespace is not itself a conflict. Database
initialization and publishing the local boot selection cannot be one transaction;
the host must recover their bounded staged/current intent through target identity
and durable receipts without guessing that a missing acknowledgement means abort.

### Native-authenticated setup and boot credentials

Pre-Core setup is a distinct temporary application profile using the verified
Shell artifact and same-origin proxy. Explicit OS-user action issues a short-lived,
process/home/Origin/purpose-bound one-use grant; redemption yields memory-only
setup authority. Ordinary Shell open, browser-binding renewal, braneID login,
loopback reachability and CORS do not grant it. The existing ADR-042 handoff
exchange remains memory-only and cannot itself inspect or mutate a home.

Trusted composition fixes the home, admitted providers and closed operation set:
storage inspection, preparation, initialization, reconciliation and maintenance.
Connection tests use the exact admitted provider and destination, its read-only
probe and transient exact-reference credentials; no vault, intent, selection or
database state is written. Retain native custody until settlement and a correlated,
content-free result; a pass never authorizes creation or replaces creation-time checks.
Authority verification precedes request-body parsing, destination disclosure and
credential resolution. The caller cannot select arbitrary code, SQL or a different
home. Setup authority cannot enter ordinary Core, plugin, capability or account
routes and cannot be promoted into normal Shell authority. No durable browser
credential registry is created outside the selected Core database.

Password entry may create host-owned boot credentials in the OS vault before Core
exists. Each attempt reserves unique host-generated `os:` references and records
a bounded private non-secret custody intent before native effects. Vault custody
binds the exact reference, role and non-secret intent identity. Creation cannot
replace an existing item; reads and cleanup reject foreign, mismatched or ambiguous
custody. Existing explicitly provisioned references remain supported and are never
treated as owned cleanup targets. Ordinary vault upsert semantics do not change.

Passwords and their derivatives remain confined to transient input and the vault.
No password, secret hash, secret length, credential-bearing DSN or secret-dependent
idempotency value enters a binding, intent, event, log or response. There is no
HTTP secret-read operation, generic vault access, plaintext fallback or prerequisite
ID registration. Native vault custody is a trusted-host boundary, not isolation
from arbitrary same-OS-user code or a machine administrator.

Vault mutation and bootstrap/database publication are not atomic. A durable
entered marker precedes each possible vault effect. Uncertain writes are reconciled
through exact owned readback and are never automatically repeated. Absence alone
does not prove an uncertain write never happened. Before any initialization
dispatch or publication may reference the credentials, durable custody records
that adoption boundary. Credentials then remain retained through interrupted
initialization, missing acknowledgements and unavailable stores.

Explicit orphan cleanup is limited to never-adopted custody with no live writer
or staged/current reference. It checks ownership and deletes the exact native
item, retaining uncertain outcomes. Abandonment cannot erase unresolved custody
or reuse its references, and forbids their later adoption. It waits for any live
native owner to settle; it is not cancellation evidence. Bounded retention fails
closed rather than evicting unresolved records. Once Core is ready, canonical
initialization/admission evidence binds the non-secret credential selection.
Bootstrap custody is not a second Core event, permission or job ledger and does
not manufacture earlier secret events.

Setup mode branches before normal runtime admission. Each mutation owns the
existing maintenance exclusion until settlement or retained recovery state.
Expiry, browser closure and HTTP cancellation stop new admission but do not cancel
or release an already-dispatched native operation. Managed maintenance retains
ADR-174's independent operator authority, explicit drain and namespace barrier.
Normal Core starts only after verified selection settlement and shutdown of setup
authority, with fresh normal Shell authority. Setup recovery does not admit a
foreign database or define a restored-history transition.

### A coherent persistence session, not a driver handle

Preserve domain/store ports. Add neutral composition/session/read/initialization
contracts only for demonstrated consumers and necessary security invariants.
The replaceable unit is a coherent persistence session and its participating
repositories, transaction and read snapshot. A store from another session or
namespace cannot silently participate in the transaction.

Core owns logical facts and invariants. Adapters own drivers, physical schema,
queries, types, indexes, locks, isolation and migrations. Use ordinary normalized
relational structures for stable facts, with explicit derived projections; a
generic JSON/EAV replacement is not portability. Engine-specific SQLite types
remain appropriate inside its adapter. SQL dialect identity is unnecessary;
observable persistence behavior must be equivalent.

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

### Same-deployment restoration

The initial supported restore targets the same managed deployment with a new
current-history identity; transfer, cloning and missing-tail disaster recovery
are excluded. An independent protected deployment admission anchor lives outside
both the selected database and restored home payload. It is bounded restore
custody, not another permission or job ledger. Missing or conflicting anchor
state cannot be reconstructed from the candidate database to admit it.

Independently authorized maintenance durably closes that admission before any
replacement, under ADR-174 exclusion. It binds one exact backup, current tail,
target history and cutover cutoff. The complete current tail, including ADR-143
deletion exclusions, must be captured under the closed barrier; unavailable tail
keeps recovery closed. Review newer and unresolved work without declaring effects
undone. Verify the selected Core-owned database, object and configuration domains;
restoring a physical database must not rewind a cohosted ID namespace.

Append a canonical history transition retaining the original initialization,
backup provenance and retained review/disposition references. Then publish the
matching external anchor and boot admission. Runtime requires all three to agree.
An entered or uncertain restore stays closed; exact intent and receipt readback
settle lost acknowledgements without repeating replacement or minting a new
history. READY in the anchor alone is insufficient. No automatic rollback follows
failed publication, and no restored authority bypasses ADR-173 reconfirmation.

This fences recognized restoration. Without a separately advanced witness it
does not detect every out-of-band same-history rollback, or replay of both anchor
and database. Ordinary provider maintenance does not advance history, and native
pre-Core setup authority alone does not authorize this restoration profile.

### Engine and storage-owner independence

PostgreSQL, Oracle, SQL Server and MySQL are intended server-engine adapters,
alongside SQLite. No engine is eligible merely because a driver connects. Its
supported versions and actual transaction, ordering, namespace, recovery and
migration behavior must pass the shared contract before selectable production use.
There is no promise that one SQL script runs unchanged on all engines or that
every engine provides transactional multi-statement DDL.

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
