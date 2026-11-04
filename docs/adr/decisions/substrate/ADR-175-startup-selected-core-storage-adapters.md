# ADR-175: Startup-Selected Core Storage Adapters

Date: 2026-10-05

## Status

Accepted

Clarified 2026-11-04 with ADR-121: local Memory generation coordination uses
operating-system shared/exclusive file locks, not independent SQLite databases.
Provider-before-scope exclusion, private persistent file identity, process-death
release and post-wait authority admission remain unchanged. These content-free
coordination files hold no corpus or permission state. Native corpus transactions
still own generation predicates and writes on every selected engine. The new
coordination format requires one running code generation per home; mixed old/new
processes are not supported, and old coordination files are not rewritten.

Clarified 2026-11-04 with ADR-123: fixed aggregate terminal commands return exact
validated native write results. Their owner retains its already proven Move
prefix within the same writer; the command cannot change those prefix facts.
Receipt validation shares that detached evidence without another history scan,
while original scope, callback mutation guards, CAS and cleanup remain mandatory.

Clarified 2026-11-04 with ADR-169: Core notification publication uses the existing
generic writer entry. Completion proof and notice writes share that independent
transaction, including selected history and local-operator ownership. No
preliminary proof reader is required. Plugin lifecycle callbacks retain their
original final lifetime check, and notification failure never changes completed
owner work or authorizes its replay.

Clarified 2026-11-04 with ADR-167: constructing an invocation-specific failure
reporter uses its captured history locally when no prior recovery episode is
needed. Failure writes admit that history; recovery retains its prior-revision
capture and comparison. Reporter construction itself has no effect authority.

Clarified 2026-11-04 with ADR-095: compaction constructors use captured Context
Profile metadata and open no storage. Initial settings selection and exact
authorization belong to the first real preparation or retention acquisition;
later effects still admit their own current facts and selected configuration.

Clarified 2026-11-04: selected adapters expose scoped canonical commands for
Job/Run/Move, brane/relation and event writes under their existing writer. Those
commands materialize caller inputs before acknowledging fixed writes and retain
the existing kernel domain services as the rule owners. Run and conversation
writers share admitted history without independent reconstruction by helpers;
arbitrary callback work cannot be acknowledged as a canonical command.

Clarified 2026-11-04 for canonical relation sets: one bounded graph command
validates distinct brane endpoints once and writes ordered canonical relation
events plus their projection sets in the original writer. Kernel domain
validation and endpoint requirements remain unchanged; adapters batch native
projection statements. A failed command cannot leave a partial event/graph set
or authorize an admitted writer to continue. Selected providers expose the same
contract to conversation publication and other independent consumers.

Clarified 2026-11-04 with ADR-121: Memory fanout plan claiming and sealed lane
collection are local custody operations and open no storage. When their caller
already owns runtime facts, those facts may be validated in place. Provider
entry, corpus callbacks and result disclosure remain separate authority owners;
all selected adapters follow the same boundary.

Clarified 2026-11-04 with ADR-123/159: internal host result handoffs consume exact
acknowledged settlement facts and perform local bookkeeping without acquiring
storage. Actual destination delivery owns the fresh authority observation and
canonical prefix comparison. Revocation after settlement still blocks disclosure;
an internal handoff grants no later authority and cannot expose provisional data.

Clarified 2026-11-04 with ADR-121/123: Recall binds its current delegation
revision and validates its intent in the claim writer; the invocation consumes
that writer's exact acknowledged result without independent preflight or intent
reads. Selected Memory corpus reads admit authority in their own snapshot and
return after confirmed cleanup and local lifetime checks, without a separate
runtime observation. Later effects and destination disclosures retain fresh
admission, and unknown commit or cleanup never permits continuation or replay.

Clarified 2026-11-04 with ADR-123: one owned worker-initialization read composes
current Profile, runtime, participant and Run facts after Computer resource
preparation. Inert constructors open no independent observation, and that read
does not invoke the Computer resolver again. Later effect authority is unchanged.
The already-consumed launch handoff validates captured binding and local custody
without independent Profile or turn reads. The initial disclosure read compares
the canonical current turn with the captured turn; initial-consent readback remains
required before worker bootstrap, which conveys no semantic request or authority.
Transferring the consumed Run's presealed Memory pair is also local custody;
current pair authority belongs to the initial disclosure read under ADR-121/123.

Clarified 2026-11-04 under the approved operation-owned storage plan: an ordinary
admitted read observes one fresh coherent snapshot, without a second admission
header acquisition. Native scope/mutation guards, captured pins, maintenance
barriers and cleanup remain mandatory. Explicit committed-prefix completion and
caller-supplied independent confirmation retain their existing semantics.

Clarified 2026-11-04 with ADR-121: exact committed Memory intents support inert
handle construction without another authority acquisition. Profile Observe
corpus writers own participant admission after waiting; the bound frontend
checks outer custody and context identity without duplicating that read.
Preparing, validating and activating the handle's local lifetime acquire no
authority; actual corpus callbacks own fresh admission in their selected session.
Provider disclosure, Recall release and independent intent owners retain their
existing admission boundaries.

Clarified 2026-11-04 with ADR-123: model claim observes local steering through
the selected transaction's existing private-input port. Detached queue facts
grant no permission; local materialization adds no storage acquisition and later
disclosure retains its own authority. No adapter-specific path is introduced.
Clarified 2026-10-09: selected persistence preserves ADR-010/121/122 authority and uncertainty.
Selected sessions expose caller-captured history only; ADR-162 retains fresh native pairing.
ADR-134/171/172 retain historical work without replay; ordinary Shell/vault/onboarding authority is unchanged.
Owner-approved 2026-10-30: retained runtime, bounded reusable connections and mandatory host-owned closure.
Owner-approved 2026-10-31, coordinated with ADR-161: immutable artifacts and at most two owned serving slots per scope;
unreleased v1 changes in place without legacy compatibility, retaining native/operator admission.
Owner-approved 2026-10-31 with ADR-160: operation-owned detached facts, generation-bound admission and
closed acquisitions/commands replace repeated helper-owned observations; typed maintenance-input recovery retains the custody rules below.
Clarified 2026-11-02/03: composed typed fact sets and atomic model start with ADR-123; host metadata validators may join their caller's owned operation without publishing provisional frontiers. Amendments authorize implementation, not engine/artifact/deployment qualification.
Clarified 2026-11-03 with ADR-095: Context begin and publication own current authority in their serialized writer, using detached facts and native mutation guards rather than separate authority snapshots.
Clarified 2026-11-03 with ADR-123: exact callback-delivery facts share the selected Run acquisition; pure validators open no independent sessions. Resource resolution remains at effect admission, and current destination authority remains at delivery.
Amended 2026-11-03 with ADR-123: aggregate terminal writers own cancellation/delegation/prefix observations and receipt validation before commit; local acknowledgement freeze and normal post-commit release open no separate snapshots.
Owner-approved 2026-11-03 with ADR-123: closed canonical-event and model-start commands return exact acknowledged-commit results without routine independent readback; commit and cleanup outcomes remain distinct.
Clarified 2026-11-03 with ADR-123/121 under the approved operation-owned storage plan: Observe claim/terminal writers own their Memory intent/outcome and exact receipt validation, with Memory fact validation in the terminal writer and no independent normal receipt acquisition.
Clarified 2026-11-04 with ADR-121: bound embedding owns its claim and settlement, joins parent/child facts within each operation, and reuses inert parent-sealed metadata without retaining authority across provider execution.
Clarified 2026-11-04 with ADR-123/095: model settlement owns exact receipt validation and Context-use lineage in its original writer, without separate receipt or terminal acquisitions.
Clarified 2026-11-04 with ADR-123: conversation publication owns its completed Run proof and exact turn receipt in one writer; immutable Run facts remain scoped to that transaction and normal acknowledgement opens no later inspection.
Amends: ADR-001, ADR-002, ADR-010, ADR-013, ADR-016, ADR-040, ADR-042, ADR-074, ADR-121, ADR-122, ADR-126, ADR-134, ADR-143, ADR-150, ADR-156, ADR-158, ADR-160, ADR-161, ADR-162, ADR-164, ADR-171, ADR-172
Builds on ADR-003, ADR-173 and ADR-174.

## Context

Core needs equivalent persistence behavior on bundled SQLite and selected server
databases. Selecting the adapter cannot depend on the feature-plugin lifecycle
that requires that database to be open. Storage replacement must preserve Core
history, atomicity, authority and uncertain-outcome semantics.

## Admission Gate

- **Concrete pressure:** personal SQLite and server engines need equivalent Core behavior.
- **Durability:** startup trust, namespace, atomicity, migration and replacement authority.
- **Alternatives:** fixed adapters prevent replacement; feature activation creates a boot
  cycle; a second registry splits authority; deferral leaves no selection.
- **Novelty:** ADR-001 SQLite mechanics and ADR-013 feature migrations cannot authorize boot.
- **Stability:** independent of engine, driver and onboarding; PostgreSQL is a proving adapter.
- **Ownership:** Core owns logical rules; adapters own persistence; host setup owns boot proof.

## Decision

### Selection and trust before Core opens

SQLite remains bundled and selected by default. Independent Core owners and managed administrators
may select another admitted adapter; ADR-174 teammates select the service, not its DB credentials.
Fresh development homes need no importer; later schema/provider upgrades still require recovery.

Storage packages are trusted infrastructure with independent startup, not feature activation.
Inert discovery, artifact verification and compatibility checks may be reused; DB-backed activation
cannot authorize opening its DB. No generic pre-Core plugin runtime or ambient DB handle follows.
Admitted startup factories receive admitted inputs, not bootstrap/discovery authority: verified revision,
destination and read-only credential resolver. The contract owns storage, probes, initialization and maintenance.
It does not consume private host bootstrap types or rediscover selection. Exposing its types grants no
feature activation, credential or maintenance authority. Setup selects an exact provider artifact through
bounded inert non-secret fields. Credential references and custody remain host-owned.
TLS verifies server identity through driver/system trust or digested imported public CA bytes;
private keys are rejected. Personal TCP is literal loopback or localhost pinned to loopback.
Managed/network destinations require TLS without downgrade. Passwords stay ephemeral until vault creation.

The private bootstrap binding holds exact provider/contract, destination, credential references,
expected store identity and bounded setup/maintenance intent, never conversations, permissions,
feature settings or Jobs. The DB cannot attest its opener; credentials use an independent host vault.
Startup requires the selected compatible artifact and namespace; failure requires explicit recovery,
never an empty SQLite fallback. Immutable initialization/store identity survive artifact changes.
Selection requires explicit operator intent, checksummed forward migration and a canonical admission receipt.
Interrupted publication retains exact intent for settlement, never older-byte fallback or arbitrary
installed bytes. Restoration alone advances history through the transition below, preserving initialization.

Personal maintenance excludes every supported runtime/command through initialization, shutdown and
settlement; supervisor-only locking is insufficient. Managed maintenance retains ADR-174's independent
operator, drain and transaction barrier. Bounded native vector provisioning is the sole online exception,
not schema migration. These cooperative boundaries do not isolate DB/filesystem administrators.
Replacement requires controlled maintenance/restart, never hot switching or feature disable/uninstall.
Admission/integrity checks prove neither benign code nor permission to import private Core modules.

Initialization rejects foreign/incompatible Core namespaces subject to the engine cohosting rules below.
DB initialization and boot publication reconcile through exact intent/receipts; missing acknowledgement is not abort.

Before public release, five bundled adapters replace private histories with bounded dependency-ordered
final-schema baselines retaining tables, values, keys, indexes, executable guards and seed rows.
Native receipts and transactional or nontransactional DDL recovery retain their engine-owned rules.
This one-time cutover admits fresh stores only; it does not rewrite applied receipts, upgrade old
stores or restore old backups. Reset needs separate selection; baseline edits are forbidden after
cutover. Evolution uses new checksummed forward migrations.

Under ADR-162, one exact normal update may delegate compatible admission for the selected provider,
destination, namespace and store identity. Before replacing files, bind old/verified candidate artifacts,
forward-maintenance scope, compatibility and provider backup/recovery prerequisites. Maintenance
exclusion and canonical receipts govern; compatible success needs no separate browser confirmation or
Resume. Different providers/destinations, destructive/incompatible or unknown migration, missing
maintenance authority and unavailable storage require guided recovery. No schema downgrade, restoration
or uncertain maintenance replay is delegated.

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

The 2026-10-24 amendment permits explicit renewal by the already-authorized tab. Initial redemption
may issue a separate memory-only credential bound to the same live native process, home, generation,
Origin and purpose, with an absolute four-hour limit from native launch. Renewal atomically consumes
that credential and replaces it and the action bearer; each bearer lasts at most fifteen minutes within
that limit. The one-use launch grant lasts sixty seconds. An expired action bearer, ordinary Shell
access or a page URL alone cannot renew setup. Native closure or entry to normal Core retires both
credentials; tab closure/reload loses renewal custody. No persistence, automatic renewal or session
extension is admitted. A lost renewal reply permits no replay. Continue setup clears passwords and
inspects state; it never repeats a database, vault or maintenance action. Dispatched work retains
independent settlement and uncertainty. ADR-175/162 accept bounded memory custody to avoid mandatory
relaunch without an unauthenticated bridge.

Before effects, vault creation reserves unique host-generated `os:` references and bounded non-secret
intent binding reference, role and ownership. Creation cannot replace an existing item; reads/cleanup
reject ambiguous or foreign custody. Operator-provisioned references are never owned cleanup targets;
ordinary vault upserts remain unchanged. Passwords/derivatives stay in transient input/vault: no hashes,
lengths, credential-bearing DSNs or secret-derived idempotency enter durable records, logs or responses.
No HTTP secret read, generic vault access, plaintext fallback or ID prerequisite follows. Vault custody
does not isolate same-user code or administrators.

Vault/DB publication is not atomic. Durable entry precedes each vault effect; uncertain writes require
exact owned readback, never automatic replay. Absence alone does not prove an uncertain write never
happened. Durable adoption precedes initialization dispatch/publication and retains credentials during
interruption/unavailability. Explicit orphan cleanup requires never-adopted ownership, no live writer
or staged/current reference, retaining uncertainty. Abandonment cannot erase unresolved custody or reuse
its references, allows no later adoption and waits for live owners. Bounded retention fails closed
rather than evicting unresolved records. Canonical initialization/admission binds credential selection;
bootstrap custody is no second event/permission/Job ledger.

Setup precedes normal admission and holds full maintenance exclusion until settled or retained for
recovery, including ADR-174's managed operator/drain barrier. Expiry, browser closure and HTTP
cancellation do not cancel or release an already-dispatched native operation. Normal Core needs
settled selection, ended setup and fresh Shell authority. Setup recovery does not admit a foreign
database or define a restored-history transition.

### A coherent persistence session, not a driver handle

Core owns neutral domain/store ports and logical invariants; contracts require real consumers or security invariants.
Adapters own native storage mechanics. Foreign-session/namespace stores cannot participate.
Behavior must be equivalent across dialects. Engine-specific SQLite types remain appropriate inside its adapter.

Every admitted adapter preserves:

- atomic events, projections/current registries and receipts, with exact affected-row/CAS semantics;
- database-enforced append-only ledger behavior within the declared trust model;
- a committed event prefix: after observing head H, no newly visible committed event has sequence <= H;
- coherent multi-query snapshots, exact scope/identity and authority-revision checks;
- finite session/lock bounds and cleaned reuse; explicit committed, confirmed-aborted and unknown
  outcomes, never automatic mutation retry after uncertain commit or possible external effect;
- exact store/namespace/history identity and invalidation after recognized history replacement,
  without claiming a copied UUID detects every rollback;
- checksummed schema history/recoverable migration and ADR-174's managed maintenance/transaction handoff.

Sequence allocation alone is not commit order. Database-enforced exclusion precedes authoritative
Core writer reads and lasts through commit; changing this serialization requires separate evidence
and an explicit semantic decision. Fixed commands validate privately, reduce events in canonical
order and may persist final projection deltas once and batch event/graph rows. Exact sequence/CAS,
canonical records, recovery states and independently meaningful commits remain. Whole-command abort
may replace fragment savepoints only inside that closed writer. No transaction spans a model,
network, computer or other external effect; contract-specific local file exclusion is unchanged.

One retained selected services instance owns bounded reusable transports below ordinary facets.
Callback views, repositories and guards cannot outlive their short lease; idle transports retain no
transaction, authority or maintenance lock. Independent confirmation has reserved bounded capacity.
Only detached typed raw facts may outlive a lease, bounded by exact owner, store/history, artifact,
full selector and canonical provenance. They contain no permission decision, secret, live handle or
callback. Every reuse requires fresh complete protected dependency evidence and local policy; missing,
ambiguous or contradictory evidence fails closed. Committed-change evidence covers projection-only
mutations/deletions and other processes; it cannot replace rollback-sensitive native mutation and
transaction-identity witnesses. Changed evidence cannot rebase an operation's sealed authority.

The owner may retain its audited structural profile only with exact provider/API, destination,
namespace, principal/roles, history and protected generation. Supported schema, privilege, trigger
and dynamic-layout changes use maintenance custody: invalidate, change, verify, then publish ready evidence.
A fresh read intersects that barrier; an old MVCC snapshot is insufficient. Scoped online vector preparation
retains object-set custody and unaffected promoted/Core availability; global role/guard changes cannot
masquerade as scoped work. Otherwise full auditing remains required; DBA/rollback claims do not expand.

A fixed callback-free acquisition composes bounded typed facts under one selected history, private scope and snapshot; a cache miss does not open a second visibility cut.
Consumers validate raw facts after native cleanup at that acquisition's coherent observation point. Nested pure validators share it; mutations require fresh acquisition for later operations, and no SELECT restarts a snapshot's freshness.
An ordinary admitted read validates its original storage identity, revision and history in one fresh coherent snapshot, without a second admission-header acquisition. Its observation point is that snapshot, not release time. Native scope/mutation guards, captured admission pins, maintenance barriers and successful cleanup remain required. Explicit committed-prefix completion or a supplied independent confirmation retains its separate observation after cleanup; neither refreshes the original facts nor grants later authority.
Function-tool worker initialization composes current Profile, runtime, participant and Run facts in its owned read after Computer resource preparation. Pure metadata validators use that snapshot. Inert Run/model constructors check captured identity without opening independent observations; initialization does not invoke the Computer resolver again. Successful cleanup precedes initial definition disclosure, and the observation never grants later effect authority.
Callback delivery uses the same exact-tail Run fact contract for current authority and the acknowledged completed prefix. It does not borrow model-admission policy or resolve a new Computer resource. Actual effect and remote-destination callbacks retain their own authority boundaries.
Host metadata validation inside an existing owned transaction uses that same selected history and scope. Its provisional observations cannot advance retained publication frontiers before successful owner settlement; plugin callbacks do not inherit this access.
Context begin and publication acquire their exact owner/runtime/grant facts within that writer; policy runs before the fixed write, and native guards reject intervening callback mutations. No separate pre-write or post-write authority read is required. Commit and cleanup precede result release; model/provider disclosure remains independently admitted outside the lease.
Closed canonical-event, model-start and shared Move T1/T2 owners return exact validated facts after acknowledged commit and confirmed scope cleanup, without a second snapshot to reread them. Provisional results cannot escape before commit.
Observe claim/terminal writers follow the same acknowledgement rule; exact Memory fact validation belongs to the terminal writer. Receipt validators retain native mutation guards, including rolled-back savepoint detection.
Aggregate Run completion follows that rule too: one writer validates local acknowledgements against canonical facts, observes private-turn cancellation, selects the current delegation CAS revision, writes and validates the terminal receipt. Requested cancellation causes rollback and transfer to the existing cancellation owner; uncertain commit/cleanup never authorizes replay.
An acknowledged Observe claim may support local at-most-once custody without rereading immutable terminal/claim facts. It grants no permission: actual Memory effect/corpus operations still admit the selected history and current authority. Only the live issuing ledger can settle it; settlement retires custody before entering storage.
Under the coordinated ADR-123/121 Observe ownership amendment, one claim transaction also appends the exact Memory intent after current grant/runtime admission; one settlement transaction appends its available Memory outcome and observation terminal. Inert drafts confer no authority. Canonical cardinality and receipt validation belong to those writers, with no separate normal provider-fact readback.
Lost commit acknowledgement remains unknown; known commit with unconfirmed cleanup remains committed,
withholds continuation and retires the transport. Neither permits replay. Independent observation is reserved
for required uncertainty classification. This replaces routine event/start, owned Move and aggregate Run receipt reads; ADR-123 retains exact aggregate receipt validation and current effect/delivery authority.
Inert operation owners and plugin database handles use captured metadata and local custody; creating or checking a handle grants no data access and opens no storage. Fresh database authority belongs to actual use, after any wait.
Under ADR-071/121, bound inference-child construction likewise retains its loaded publication and binding locally, without advancing a frontier. The actual child admission owns current runtime and grant facts; an unused optional child opens no observation.
Bound embedding claims join parent/child authority, metadata currentness, optional prior failure facts and the started event in one writer. Settlement joins the outcome and invocation trace with current release authority; no provider call spans either transaction. Metadata already sealed by the parent is reused without another provider-options callback. Subsequent credential/effect callbacks still acquire their own current authority. Unknown commit or cleanup never grants dispatch, release or replay.
Model settlement likewise records its Context-generation use and validates its exact receipt within the original writer. The selected session exposes the same bounded receipt facts on every adapter; no helper acquires another session. Native guards protect pure receipt validation, and acknowledged commit plus confirmed cleanup precede local acknowledgement or delivery.
Conversation publication reuses its writer's proven completed Run facts while validating the newly written canonical turn. The fixed publication writes leave those Run facts unchanged; native guards protect validators, and commit plus confirmed cleanup replace a normal post-publication inspection. Cancellation and exceptional uncertainty retain their existing rules.
Generic phases and admitted database-only plugin callbacks retain witnesses, authority bracketing, scope and cleanup; no lease escapes between callbacks. An admitted serialized writer validates storage admission within its own transaction, without a second transport observing the pre-commit state. Ordinary admitted reads own one fresh snapshot; explicitly confirmed read phases retain their separate visibility rules. Observations grant no later effect after reentry, waiting or expiry.
An independent exact committed receipt may share acquisition with current authority. A proven commit
followed by denial remains committed; withhold the next effect/release, never relabel abort or retry.

The pool owns settings; unchecked raw mutation dirties or retires a transport, and failed cleanup or
unknown native state prevents reuse. Returning a transport preserves external history custody.
Operator/external-plugin authority stays separate; feature plugins cannot close the shared runtime.
Host-owned closure fences new work/leases, settles consumers/readers, closes storage, then releases
maintenance exclusion. Timeout is not settlement; report active resources and failed cleanup. Closure is
idempotent; unused closure reads no credentials and cannot undo acknowledged commit. Facets borrow selected services.
Under exact API digest admission, stale packaged adapters fail before import; incomplete lifecycle contracts
fail before readiness. No no-op closure, private bundled-provider fallback or global connection cache follows.
Contract IDs participate in immutable initial-binding identity; exact maintenance and feature ownership remain.
Admission retention needs complete mutation coverage, never TTL, notification or cached allow decisions.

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

Compatible updates may share immutable artifacts and at most two admitted serving slots per exact
source/provider, corpus, facet set, privacy/tenant and vector/index-semantic scope. Persist exact
generation-to-serving-revision bindings and membership in the selected database. Names,
dimensions and historical membership confer no query/reuse authority. ADR-161 owns inheritance
receipts/current-only query lifetime; every supported adapter implements the same logical persistence contract.

Ordinary publication applies bounded DML only to the private successor representation. DDL,
initial index construction, reorganization and retirement retain separate operator authority.
Cross-process shared query custody begins before the coherent snapshot and lasts through native
cleanup settlement; reuse requires exclusive custody. Readers, failed cleanup and unresolved effects block reclamation, not permit
extra slots or replay. Evidence covers Branespace SQL, resources, copying and explicit rebuilds.
Native VECTOR/ANN engines own their internal algorithms; optional internal diagnostics are not an
application-admission prerequisite. Native correctness, currentness, custody and bounded application
operations remain required. Acceptance admits no native recipe, resource envelope or deployment.

Selected-DB Job/event intent and normalized adapter records bind one maintenance owner per object set.
DDL is separate from content publication transactions. Uncertainty requires reconciliation of retained
intent with exact native catalog definitions; existence or expiry grants no success/replay authority.
General migration/replacement/restoration excludes all work; recovery includes dynamically created
objects and unresolved provisioning intent. Model/receipt/promotion authority is unchanged.
Existing promoted generations stay usable during preparation; retirement waits for query/writer
custody and preserves uncertainty. An incompatible model selection does not itself authorize re-embedding old data.

Validate engine/version/edition, extensions, dimensions, metric, algorithm and resources before dispatch.
Unsupported pairings fail visibly: no private DB, truncation, silent precision/algorithm change or
unbounded exact-search fallback. ADR-161's pure planner seals bounded host-validated index semantics in
its descriptor. It receives no database or maintenance authority. This exception avoids model-change
shutdown at the cost of separate DDL authority, catalog reconciliation and custody; it admits no
extension, preview feature, engine profile or release.

### Controlled preparation of plugin-declared record schemas

ADR-013 requires selected-adapter preparation/verification of exact ADR-150 fields, children and keys
bound to instance/history, artifact, declaration and compiler before activation. Discovery is inert;
ordinary record sessions use DML only. No plugin SQL is admitted. Separate operator authority and
exclusive maintenance apply; active work postpones preparation. Managed operators may prepare earlier.
Under explicit maintenance custody, full canonical operator admission may acquire typed record-preparation
input facts while the ordinary profile is nonready. One coherent snapshot binds exact selected revision/history,
one plugin's lifecycle and pending activity. No ordinary fallback, effects or generic callbacks are admitted;
the result is not DDL authority, and preparation rechecks its exact inputs under maintenance custody.
CLI/Web share readiness rules with distinct custody. Supervised Web may admit ADR-164's pending native
preparation handoff, not activation success. Reserve idle admission first; only the initiating response is
exempt from settlement. After response handling and proven shutdown, the exclusive native owner revalidates
instance/history, plugin source/artifact/declarations and preserved HTTP actor/Origin authority, then invokes
shared preparation/activation once; never substitute CLI authority. Unsupported Web refuses before effects with an actionable maintenance path.
Success requires durable activation and verified new-runtime correspondence; ambiguity grants no retry.
Normalized intent, expected catalog objects and outcomes remain in the selected DB. Partial DDL requires
exact catalog reconciliation before retry; existence/expiry proves neither completion nor replay authority.
Historical declarations/tables survive uninstall. Recovery inventory and mutation guards retain exact
objects and unresolved intent; prefixes are not admission proof. Native fields/keys commit atomically with
content, graph, events, current projection and idempotency. Per-declaration custody/deferred activation
admit no runtime or generic DDL, plugin-controlled restart, private fallback or shared JSON/EAV writer.

### Same-deployment restoration

Restore targets the same selected provider, destination and immutable store identity under ADR-174
maintenance or the personal native owner; personal recovery does not enroll a managed service.
Transfer, cloning, schema downgrade and missing-tail disaster recovery are excluded. A protected anchor
outside both the selected database and restored home payload retains bounded restore custody, not
business data; missing/conflicting state cannot be reconstructed from the candidate database.

Capture requires settled work and exclusive maintenance custody. Typed infrastructure ports give the
adapter native exclusion, coherent export and schema/archive validation. Separately capture referenced
files and required non-secret configuration; bind all domains, exact selection/history and digests in
the manifest. Utility exit or home-only copy is insufficient. External plugin DBs and vault/independent
trust custody retain their declared separate scope.

Explicit restoration closes admission and binds exact backup, tail, target history and cutoff. Capture
the complete current tail, including ADR-143 deletion exclusions; unavailable tail keeps recovery closed.
Review newer/unresolved work without declaring effects undone. Verify DB/object/configuration domains;
restoration must not rewind a cohosted ID namespace. Append a canonical history transition retaining the
original initialization, backup provenance and review/disposition references, then matching external
anchor and boot admission. Runtime requires all three to agree. Uncertainty stays closed; exact intent/
receipt readback settles acknowledgement without repeating replacement or minting a new history.
READY in the anchor alone is insufficient. Failed publication permits no rollback; ADR-173 reconfirmation
remains required. Old queued/routing/schedule receipts grant no replay; schedule resumption captures new intent.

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

Engine admission requires version/transaction/ordering/namespace/recovery/migration conformance, not connectivity, shared SQL syntax or assumed transactional DDL.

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

Native media is temporary recovery material; stream bounded chunks into the owner's private archive
without whole-file loads or arbitrary size ceilings. The final archive and independent recovery anchor
retain Core-only custody. Native checksums and instance/history/schema validation remain necessary.
Unknown native outcomes retain their exact media and operation records without replay. DBA-provisioned
shared storage replaces custom row reconstruction/Core transfer services; runtime SQL privileges,
restoration authority and release qualification remain unchanged.

### One instance database and a separate file store

One selected database holds all instance-owned relational data: message bodies, structured business
documents, Memory propositions/revisions, embedding vectors, index generations, tombstones, operation
receipts, checkpoints and migration records. SQLite selection uses one instance database too.
Plugin-private means logical ownership and scoped access, not a second database. This replaces
ADR-013/121/156/158/161 separate custody and ADR-150 filesystem content. Bounded owner contracts give the
selected adapter native schema/constraints/transactions/vector persistence/search; plugins retain field
meaning, retention, ranking and behavior. Physical co-location grants no raw Core SQL, cross-plugin read
or generic shared writer. Never retarget legacy private-SQL facets at Core. Native source/version, space,
history and generation integrity and current authorization, deletion and projection freshness checks
remain necessary. Co-location neither merges transactions nor changes model-dispatch, receipt, promotion
or uncertain-outcome state machines.

PDFs, images, videos, uploads and generated file bytes remain in a dedicated file store, with
identities, metadata, relationships and lifecycle in the database. Current local directories may
later have a separately selected remote implementation. File/DB effects still require
reconciliation; no large-file BLOB or cloud implementation follows.

Instance-owned relational models use at least third normal form (3NF), with explicit candidate keys,
typed relationships, foreign keys, uniqueness and domain constraints equivalent across five engines.
Entities/relationships cannot hide in serialized documents or generic key/value substitutes. Owner
contracts govern authority/effects; SQL custody moves no feature behavior. Immutable event envelopes,
exact encodings and opaque values may keep their contracts. Such encodings do not replace relational
entities or referential integrity. Durable events remain canonical and normalized projections remain
rebuildable. Denormalization names canonical inputs/rebuild semantics; JSON alone proves no correction.

Bootstrap bindings, vaults, device keys, executables, locks and rebuildable caches retain infrastructure
custody, never application records/effect ledgers. External plugin DBs require explicit owner, connection
and location under capability/connection contracts, secret references and effect policy. Core selection
sets no external engine or access/business/mirroring/model-disclosure authority. ADR-154 keeps separate
record-authority switching without hidden mirrors, fallback or cross-owner transactions. Calling managed
state external evades no custody; external owners manage schema, without external DDL or generic DB grants.

Each adapter proves its version/features; unavailable storage or vector support never permits a
hidden SQLite fallback. Fresh databases and a dev reset when ready are approved. Legacy split-store
import, compatibility shims and preservation of the old development data are not requirements; no
other deployment may be wiped. Current-version backup/restore preserves identities, exact vectors,
tombstones and uncertainty and does not replay or re-embed work. Backup identifies database, files
and independent trust custody; recognized restored history stays fenced. Approval does not claim
existing split stores conform.

### Package boundary and precedence

The kernel owns neutral primitives, ports and rules; app composition selects providers. Native DB code stays in
`branespace.data_layer` or admitted infrastructure, never kernel/surfaces/bootstrap. Bootstrap owns setup/binding/credentials, not integrations.

- ADR-001's plain SQL, `BEGIN IMMEDIATE` and atomic forward migrations remain SQLite
  mechanics; other adapters own checksummed forward migration/recovery, without assumed DDL rollback.
- ADR-002's canonical append-only events are storage-independent. SQLite triggers
  remain valid; other adapters enforce equivalent append-only and committed-prefix semantics.
- ADR-010 grants persist through the selected adapter. Local authority, exact tuple,
  lifecycle, CLI-only generic mutation, registered risk and fixed recovery remain unchanged.
- ADR-013 confines ordinary plugin changes to their logically owned data through admitted storage contracts. Infrastructure
  owns native migrations; plugin SQL gains no access to shared Core or other-plugin tables.
- ADR-016 retains feature activation/loading; admitted startup storage keeps its separate pre-Core
  lifecycle and cannot be disabled through feature activation.
- ADR-143 known deletion exclusions survive recognized restoration; old-history
  cleanup requires separate current-history admission by its existing owner.

## Consequences

One canonical Core store requires conformant engines, recoverable startup and explicit operator authority.
