# ADR-175: Startup-Selected Core Storage Adapters

Date: 2026-10-05

## Status

Accepted

Amended with ADR-013 and ADR-164 on 2026-11-27 for owner-requested, user-controlled
record preparation and recovery across supported storage adapters.

Owner-approved 2026-11-25 with ADR-161. The Oracle conversation-search amendment covers provisioning per configured embedding space.
Owner-approved 2026-11-18 with ADR-159/160: native visit boundaries replace repeated fixed-read witnesses and prompt-time structural audits; direct exit authority and writer predicates stay current.
The 2026-11-16 prompt-owned change proof replaces the 2026-11-12 timed host-only and 2026-11-15 writer-only limits. Unchanged derived facts need no repeated acquisition or reconstruction.
With ADR-095/105/138, the owner-approved 2026-11-14 context delta amendment uses this same canonical writer and current-boundary discipline on all engines.

The 2026-11-12 ADR-071/159/160/161/162 amendment introduced preparation observations and commit signals. The prompt proof policy below supersedes its retention restrictions; maintenance barriers, independent confirmations and the shared wake reconciliation remain unchanged.

Consolidated 2026-11-04: editorial only; prior authority, outcome and qualification rules remain. Owner-approved 2026-10-24 with
ADR-162: bounded native setup renewal. Owner-approved 2026-10-30: retained services, reusable connections and host-owned closure.
Owner-approved 2026-10-31 with ADR-161: immutable artifacts, two serving slots and unreleased v1 replacement. Owner-approved 2026-10-31
with ADR-160: operation-owned facts, generation admission and closed commands. Owner-approved 2026-11-03 with ADR-123:
canonical-event/model-start acknowledged results. Amended 2026-11-03 with ADR-123: aggregate terminal observation, writes and receipt
validation share one writer; local acknowledgement and normal post-commit release open no snapshots. Clarified 2026-10-09 and
2026-11-02–05: selected persistence preserves ADR-010/116/121/122 authority and uncertainty, ADR-162 native pairing and ADR-134/171/172
historical work without replay. They coordinate operation ownership with ADR-095/116/121/123/125/159/167/169, retaining ordinary Shell,
vault and onboarding authority. Amendments authorize implementation, not engine, artifact or deployment qualification.

Amends: ADR-001, ADR-002, ADR-010, ADR-013, ADR-016, ADR-040, ADR-042, ADR-074, ADR-121, ADR-122, ADR-126, ADR-134, ADR-143, ADR-150, ADR-156, ADR-158, ADR-160, ADR-161, ADR-162, ADR-164, ADR-171, ADR-172

Builds on ADR-003, ADR-173 and ADR-174.

## Context

Bundled SQLite and selected server databases must preserve equivalent Core history, atomicity, authority and uncertain outcomes across replacement. Adapter selection precedes the database-backed feature lifecycle.

## Admission Gate

- **Concrete pressure:** personal SQLite and server engines need equivalent Core behavior.
- **Durability:** startup trust, namespace, atomicity, migration and replacement authority.
- **Alternatives:** fixed adapters prevent replacement, feature activation creates a boot cycle, a second registry splits authority, and deferral leaves no selection.
- **Novelty:** ADR-001 SQLite mechanics and ADR-013 feature migrations cannot authorize boot.
- **Stability:** independent of engine, driver and onboarding; PostgreSQL is a proving adapter.
- **Ownership:** Core owns logical rules; adapters own persistence; host setup owns boot proof.

## Decision

### Selection and trust before Core opens

SQLite remains bundled and selected by default. Independent Core owners and managed administrators may select an admitted adapter. ADR-174 teammates select the service only.
Storage packages receive independent infrastructure admission before Core opens. Inert discovery, verification and compatibility checks may be reused. Database-backed activation cannot open its own database.
There is no generic pre-Core plugin runtime or ambient handle. Factories receive verified revision, destination and read-only credential resolution, not private bootstrap types or discovery powers.
The contract owns storage, probes, initialization and maintenance. Merely exposing types grants none of those authorities. Setup selects exact artifacts through bounded inert non-secret fields.

Host-owned bootstrap custody retains provider/contract, destination, credential references, expected store identity and bounded
setup/maintenance intent, never application data, permissions or Jobs. The DB cannot attest its opener; credentials use an independent
vault. TLS verifies server identity using driver/system trust or digested public CA bytes, rejecting private keys. Personal TCP is
literal loopback or pinned localhost; managed/network destinations cannot downgrade. Passwords remain ephemeral until vault creation.
Startup requires compatible selected artifact/namespace, never an empty SQLite fallback. Artifact changes preserve initialization/store
identity. Explicit operator intent, checksummed forward migration and canonical admission receipts govern selection. Interrupted
publication retains exact intent, not older or arbitrary installed bytes. Only controlled restoration advances history.

Personal maintenance excludes all runtimes and commands through initialization, shutdown and settlement. A supervisor lock alone cannot do this. Managed maintenance retains ADR-174's independent operator, drain and transaction barrier.
Only bounded native vector provisioning permits online preparation. Replacement requires maintenance and restart. Hot switching and feature disable or uninstall cannot replace storage.
The cooperative checks do not isolate administrators, prove benign code or authorize private Core imports. Initialization rejects foreign or incompatible namespaces under the cohosting rules below.
Intent and receipt reconciliation joins database initialization with boot publication. Missing acknowledgement leaves the outcome uncertain.

The pre-public baseline cutover replaces five private migration histories with dependency-ordered final schemas, preserving tables, values, keys, indexes, guards and seeds. Native receipts and transactional or nontransactional DDL recovery retain their engine-owned rules.
This one-time cutover admits fresh stores only. It does not rewrite applied receipts, upgrade old stores or restore old backups. Reset needs separate selection. Baselines become immutable and evolve through checksummed forward migrations.

ADR-162 normal updates may delegate exact compatible admission for the same provider/destination/namespace/store. Before file replacement, bind old/verified candidate artifacts, forward scope, compatibility and recovery prerequisites.
A same-user native review of a verified, previously paired default Personal workspace can record its participation under ADR-162. That review reads the existing selected store and grants no storage maintenance.
Maintenance exclusion and canonical receipts remain; success needs no extra confirmation or Resume. Changed destinations/providers, destructive/incompatible/unknown migration, missing maintenance authority or unavailable storage require guided recovery.
No downgrade, restoration or uncertain replay is delegated.

### Native-authenticated setup and boot credentials

Verified Shell/same-origin proxy setup requires a native OS-user action issuing a sixty-second, one-use,
process/home/Origin/purpose-bound grant redeemed into memory. Ordinary Shell, renewal, braneID, loopback, CORS and ADR-042 handoff grant
no setup access. Trusted composition fixes home, admitted providers and inspection/preparation/initialization/reconciliation/maintenance
operations. Probes use transient exact-reference credentials, writing no vault, intent, selection or DB state. Native custody lasts
through correlated content-free settlement; a pass cannot authorize creation. Authority verification precedes request-body parsing,
destination disclosure and credential resolution. Setup selects no arbitrary code, SQL or home, enters no ordinary
Core/plugin/capability/account routes, and cannot be promoted into normal Shell authority. No durable browser credential registry is
created outside the selected Core database.

The 2026-10-24 amendment permits explicit renewal by the authorized tab through a separate memory-only credential bound to the same
native process/home/generation/Origin/purpose, with an absolute four-hour limit from native launch. Renewal atomically consumes that
credential and replaces it and the action bearer; bearers last at most fifteen minutes within that limit. An expired action bearer,
ordinary Shell access or a page URL alone cannot renew setup. Native closure/normal Core retires both; reload/closure loses tab custody.
No persistence, automatic renewal or extension follows. A lost renewal reply permits no replay. Continue setup clears passwords and
inspects state; it never repeats a database, vault or maintenance action. Dispatched work retains independent settlement; bounded memory
custody replaces mandatory relaunch only.

Vault creation reserves unique host-generated `os:` references and non-secret role/ownership intent first. Creation cannot replace an
existing item; ambiguous/foreign reads or cleanup fail. Operator references are never cleanup targets; ordinary upserts remain
unchanged. Secrets/derivatives stay transient or vaulted, never hashes, lengths, DSNs or idempotency in logs/records/responses. No HTTP
secret read, generic vault, plaintext fallback or ID prerequisite follows; same-user/admin isolation is not claimed. DB/vault
publication is non-atomic: entry precedes effects; uncertain writes need exact owned readback, never replay. Absence alone does not
prove an uncertain write never happened. Durable adoption precedes dispatch/publication; interruption retains credentials. Orphan
cleanup needs never-adopted ownership, no live writer or staged/current reference and settled uncertainty. Abandonment cannot erase
unresolved custody or reuse its references; it waits for live owners and forbids later adoption. Bounded retention fails closed rather
than evicting unresolved records. Canonical admission binds credentials; bootstrap is no second permission/event/Job ledger.

Setup holds full maintenance exclusion, including ADR-174 managed operator/drain custody, until settlement or retained recovery. Expiry,
browser closure and HTTP cancellation do not cancel or release an already-dispatched native operation. Normal Core requires settled
selection, ended setup and fresh Shell authority. Setup recovery does not admit a foreign database or define a restored-history transition.

### A coherent persistence session, not a driver handle

Core owns neutral domain/store ports and logical invariants; contracts require real consumers or security invariants. Adapters own
native storage mechanics. Foreign-session/namespace stores cannot participate. Selected sessions expose caller-captured history only;
ADR-162 owns fresh native pairing. Behavior must be equivalent across dialects. Engine-specific SQLite types remain appropriate inside
its adapter.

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

Sequence allocation alone is not commit order. Database-enforced exclusion precedes authoritative Core writer reads and lasts through
commit; changing this serialization requires separate evidence and an explicit semantic decision. Fixed commands validate privately,
reduce events in canonical order and may persist final projection deltas once and batch event/graph rows. Exact sequence/CAS, canonical
records, recovery states and independently meaningful commits remain. Scoped commands materialize caller inputs and retain existing
kernel domain services as rule owners; arbitrary callback writes cannot be acknowledged. The relation-set command validates distinct
brane endpoints once, preserving ordered canonical events and kernel endpoint policy while adapters batch projections. A failed command
cannot leave a partial event/graph set or allow its admitted writer to continue. Run and conversation helpers share admitted history.
Whole-command abort may replace fragment savepoints only inside that closed writer. No transaction spans a model, network, computer or
other external effect; contract-specific local file exclusion is unchanged.

One retained selected services instance owns bounded reusable transports below ordinary facets. Callback views, repositories and guards
cannot outlive their short lease; idle transports retain no transaction, authority or maintenance lock. Independent confirmation has
reserved bounded capacity. Only detached typed raw facts may outlive a lease, bounded by exact owner, store/history, artifact, full
selector and canonical provenance. They contain no permission decision, secret, live handle or callback. Except for the bounded
preparation observations below, every reuse requires fresh complete protected dependency evidence and local policy; missing, ambiguous
or contradictory evidence fails closed. Committed-change evidence covers projection-only mutations/deletions and other processes; it
cannot replace rollback-sensitive native mutation and transaction-identity witnesses. Changed evidence cannot rebase an operation's
sealed authority.

Owner-approved 2026-11-18 amendment. Old rule: repeated native witnesses and structural audits could surround each fixed adapter read.
New rule: native transaction identity and mutation checks run at visit start and end, after each indivisible adapter-owned write command or fragment, and before and after callbacks outside the adapter. No arbitrary callback interleaves a fixed write.
An unchanged read segment within a visit contains only fixed adapter-owned reads on an untouched connection; writes, outside callbacks or other connection access end the segment, not the visit. Only this segment omits intermediate native probes.
At most one protected change-counter read serves an unchanged read segment when the adapter proves its isolation/currentness; otherwise fresh counter reads remain required. Another fixed read does not end the segment or create a new visit.
Schema, trigger, privilege and dynamic-layout structure is audited at startup, physical connection open and owned maintenance, not per prompt. Retention binds exact provider/API, destination, namespace, principal/roles, history and existing admission custody.
Supported structural changes use maintenance custody: invalidate pooled connections and audited profiles, change, reopen and re-audit before ready. A fresh existing schema-current revision detects another Core's maintenance and retires the stale transport for reopen/re-audit; an old MVCC snapshot is insufficient. Privileged out-of-band schema, trigger or grant changes require close/restart.
Scoped online vector preparation retains object-set custody and unaffected promoted/Core availability; global role/guard changes cannot masquerade as scoped work. Ordinary foreign data writes remain detected; DBA/rollback claims do not expand.
Reason: repeated probes inside a fixed read sequence add round trips without new evidence. Unexpected or unknown native state invalidates the visit; native rollback-sensitive witnesses, cleanup and direct release authority remain mandatory.

Fixed callback-free acquisitions compose existing bounded typed fact sets under the same selected history and private scope; a cache miss does not open a second visibility cut.
Batched event windows preserve independent bounds, exact string correlations, order, input alignment and duplicate evidence; a later call observes preceding writes.
Consumers validate raw facts after native cleanup at that acquisition's coherent observation point. Nested pure validators share it; mutations require fresh acquisition for later operations, and no SELECT restarts a snapshot's freshness. The 2026-11-05 ADR-071/079 clarification applies the same ownership to public model admission: generic and exact primary/downstream grants share one read; invocation joins fresh admission, prior recovery facts and started in one claim writer, with no provider callback inside a storage phase.
An ordinary admitted read validates its original storage identity, revision and history in one fresh coherent snapshot, without a second admission-header acquisition. Its observation point is that snapshot, not release time. Native scope/mutation guards, captured admission pins, maintenance barriers and successful cleanup remain required. Explicit committed-prefix completion or a supplied independent confirmation retains its separate observation after cleanup; neither refreshes the original facts nor grants later authority.
Function-tool worker initialization composes current Profile, runtime, participant and Run facts in its owned read after Computer resource preparation. Pure metadata validators use that snapshot. Inert Run/model constructors check captured identity without opening independent observations; initialization does not invoke the Computer resolver again. Successful cleanup precedes initial definition disclosure, and the observation never grants later effect authority.
The consumed launch validates binding and local custody without independent Profile or turn reads;
Memory pair transfer is local too. Initial disclosure compares the canonical current turn and admits
pair authority. Initial-consent readback still precedes bootstrap, which conveys no semantic request.
Callback delivery uses the same exact-tail Run fact contract for current authority and the acknowledged completed prefix. It does not borrow model-admission policy or resolve a new Computer resource. Actual effect and remote-destination callbacks retain their own authority boundaries.
Internal host handoffs use acknowledged settlements locally, never provisional facts or fresh leases.
Revocation after settlement still blocks disclosure; later admission belongs to actual delivery.
Memory fanout claiming and sealed lane collection are local custody operations; supplied runtime
facts may be validated in place, while provider, corpus and disclosure owners retain admission.
Host metadata validation inside an existing owned transaction uses that same selected history and scope. ADR-159 Profile grant inspection and mutation share their owned phase with prepared child, service and channel validators; exact grant revisions and command receipts are validated inside the writer and released after commit and confirmed cleanup. Independent completed-command reconciliation never renews grants. Provisional observations cannot advance retained publication frontiers before successful owner settlement; plugin callbacks do not inherit this access.
Under ADR-095, compaction constructors use captured Context Profile metadata without storage;
first preparation or retention selects settings and exact authority. Later effects admit current facts.
Context begin and publication acquire their exact owner/runtime/grant facts within that writer; policy runs before the fixed write, and native guards reject intervening callback mutations. No separate pre-write or post-write authority read is required. Commit and cleanup precede result release; model/provider disclosure remains independently admitted outside the lease.
Model claim observes steering through the selected transaction's existing private-input port;
detached queue materialization is local and grants no permission or later disclosure authority.
Closed canonical-event, model-start and shared Move T1/T2 owners return exact validated facts after acknowledged commit and confirmed scope cleanup, without a second snapshot to reread them. ADR-123 and ADR-125 initial challenge preparation/decisions likewise return their native commands' exact receipts from one admitted writer; later consumption retains its independent CAS and custody. ADR-115 delegation intent/settlement follows this rule; a failed settlement permits its failure variant only after live-owner rollback proof and confirmed cleanup. Uncertain commit or cleanup permits no replacement terminal. Provisional results cannot escape before commit.
ADR-116's single-Move initialization and closure use admitted writers with scoped canonical commands; guarded terminal validation shares closure. Its strict model child joins authority/intent/start in claim and terminal/trace/Context use in settlement. ADR-121's Memory-aware selection follows the same rule, with guarded prefix and receipt validation inside its writer. Commit and cleanup precede receipt release; later effects retain fresh authority.
Observe claim/terminal writers follow the same acknowledgement rule; exact Memory fact validation belongs to the terminal writer. Receipt validators retain native mutation guards, including rolled-back savepoint detection.
Aggregate Run completion follows that rule too: one writer validates local acknowledgements against canonical facts, observes private-turn cancellation, selects the current delegation CAS revision, writes and validates the terminal receipt. Requested cancellation causes rollback and transfer to the existing cancellation owner; uncertain commit/cleanup never authorizes replay.
The aggregate command cannot change its already-proven detached Move prefix. Receipt validation
shares that detached evidence without another scan; original scope, mutation guards, CAS and cleanup apply.
An acknowledged Observe claim may support local at-most-once custody without rereading immutable terminal/claim facts. It grants no permission: actual Memory effect/corpus operations still admit the selected history and current authority. Only the live issuing ledger can settle it; settlement retires custody before entering storage.
Under the coordinated ADR-123/121 Observe ownership amendment, one claim transaction also appends the exact Memory intent after current grant/runtime admission; one settlement transaction appends its available Memory outcome and observation terminal. Inert drafts confer no authority. Canonical cardinality and receipt validation belong to those writers, with no separate normal provider-fact readback.
Recall's claim writer binds the current delegation revision and validates intent; dispatch consumes
its acknowledged result without preflight or intent reads. Corpus reads admit authority in their snapshot,
then confirm cleanup and local lifetime without a separate runtime observation.
Later effects and destination disclosures retain fresh admission.
Lost commit acknowledgement remains unknown; known commit with unconfirmed cleanup remains committed,
withholds continuation and retires the transport. Neither permits replay. Independent observation is reserved
for required uncertainty classification. This replaces routine event/start, owned Move and aggregate Run receipt reads; ADR-123 retains exact aggregate receipt validation and current effect/delivery authority.
Inert operation owners and plugin database handles use captured metadata and local custody; creating or checking a handle grants no data access and opens no storage. Fresh database authority belongs to actual use, after any wait.
Under ADR-121, exact committed Memory intents support inert handle construction. Observe corpus
writers own participant admission after waiting; frontends check outer custody and context identity.
Provider disclosure, Recall release and independent intent owners retain their admission boundaries.
Under ADR-071/121, bound inference-child construction likewise retains its loaded publication and binding locally, without advancing a frontier. The actual child admission owns current runtime and grant facts; an unused optional child opens no observation.
Bound embedding claims join parent/child authority, metadata currentness, optional prior failure facts and the started event in one writer. Settlement joins the outcome and invocation trace with current release authority; no provider call spans either transaction. Metadata already sealed by the parent is reused without another provider-options callback. Subsequent credential/effect callbacks still acquire their own current authority. Unknown commit or cleanup never grants dispatch, release or replay.
Model settlement, including ADR-071/079 bound inference, records Context-generation use and validates its receipt in the original writer. Bound claim joins exact authority, typed validation and started; compaction preparation and post-callback authority retain their own observations. Optional tracing remains independent. Every adapter exposes the same receipt facts. Native guards protect pure receipt validation, and commit plus confirmed cleanup precede acknowledgement or delivery.
Conversation publication reuses its writer's proven completed Run facts while validating the newly written canonical turn. The fixed publication writes leave those Run facts unchanged; native guards protect validators, and commit plus confirmed cleanup replace a normal post-publication inspection. Cancellation and exceptional uncertainty retain their existing rules.
Generic phases and admitted database-only plugin callbacks retain witnesses, authority bracketing, scope and cleanup; no lease escapes between callbacks. An admitted serialized writer validates storage admission within its own transaction, without a second transport observing the pre-commit state. Ordinary admitted reads own one fresh snapshot; explicitly confirmed read phases retain their separate visibility rules. Prompt-owned reuse follows the proof policy below and alone grants no effect.
An independent exact committed receipt may share acquisition with current authority. A proven commit
followed by denial remains committed; withhold the next effect/release, never relabel abort or retry.

ADR-167 reporter construction uses captured history locally when no prior episode is needed; failure writes admit it, and recovery
retains its prior-revision capture and comparison. ADR-169 notification completion proof and notice writes share their independent
generic writer, including history/operator ownership, without preliminary reads. Plugin lifecycle callbacks retain final lifetime
checks; notice failure cannot change completed work or authorize replay.

The pool owns settings; unchecked raw mutation dirties or retires a transport, and failed cleanup or
unknown native state prevents reuse. Returning a transport preserves external history custody.
Operator/external-plugin authority stays separate; feature plugins cannot close the shared runtime.
Host-owned closure fences new work/leases, settles consumers/readers, closes storage, then releases
maintenance exclusion. Timeout is not settlement; report active resources and failed cleanup. Closure is
idempotent; unused closure reads no credentials and cannot undo acknowledged commit. Facets borrow selected services.
Under exact API digest admission, stale packaged adapters fail before import; incomplete lifecycle contracts
fail before readiness. No no-op closure, private bundled-provider fallback or global connection cache follows.
Contract IDs participate in immutable initial-binding identity; exact maintenance and feature ownership remain.
### Prompt-owned change proofs (2026-11-16 amendment)

Old rule: host-only observations expired after ten seconds, at model-request claim or user wait; every effect/disclosure boundary
rebuilt its complete current facts, and writer-local facts ended with the writer. This repeated unchanged reads and derivations.
New rule, owner-approved 2026-11-16: one explicit prompt owner retains facts and their validated derivations while it proves that no
local commit touched their complete dependencies and a protected database change counter excludes an intervening other-process write.
Without that proof it reads again. A time limit alone does not require a reread; semantic credential, consent and catalog deadlines
still bind. No permission decision or message text survives a prompt. No observation survives a human wait or a rolled-back transaction.

A stage acquires its facts once as sets and explicitly hands them to its pure validators. Native transaction checks follow the 2026-11-18 visit rule;
independent confirmations, custody/path checks and public plugin edges remain unchanged. No native lease or transaction witness is carried between
phases. Stored message content is verified on its first read in a prompt and again in the build making the model request, not between
those points while its change proof holds. Reuse does not substitute object identity, timestamps or notifications for mutation coverage.

At every irreversible exit, read fresh the rows directly authorizing it: the grant, consent, binding, turn state and cancellation.
Exits include content handed to a model, provider, plugin or worker, tool dispatch, credential release and approval consumption.
Other facts and derivations rest on the current change proof. Treat an uncertain exit as an exit. Writers still check the rows they
change in their own transaction; acknowledged commit and confirmed cleanup precede reuse of their results. Rollback discards observations.
Capture dependency versions before acquisition and fence publication through commit/rollback settlement. Unclassified mutations,
incomplete coverage, overlapping unaccounted writers and unknown outcomes invalidate reuse; monotonic versions cannot be republished
out of order. A process-local invalidation by itself cannot exclude another process's write. Events remain canonical and old records
remain readable; an unknown effect stays unknown and is never automatically retried. Maintenance admission is unchanged.

One shared reconciliation observes current work and change facts at most once per ten seconds in the absence of signals. Successful
local commits signal waiters; signals coalesce, and semantic deadlines wake independently. A signal carries no facts or authority.
Consumers still read fresh facts before acting after a wait. Keyed projections describe open work rather than historical event
existence. Restart drops observations and signals. This wake fallback never substitutes for an exit's current change proof.

### Bounded online native vector provisioning

Explicit embedding/indexing configuration may prepare native objects online through the selected trusted adapter's closed port and
separate operator credential. Runtime has no DDL authority; plugins receive no credentials, SQL executor, object names or DDL callback.
Queries/discovery/activation cannot provision. Bind instance/history, owner/generation, admitted index specification and exact
model/revision, preprocessing, normalization and metric space; dimensions alone are insufficient. Known representation selects adapter
identifiers and variable-width/scoped indexes or fixed-width child tables. Native FKs preserve source/version/generation integrity;
canonical application tables cannot be altered.

Oracle conversation search uses one clearly named, fixed-dimension embeddings table and one database-maintained cosine index per configured semantic space.
Explicit configuration or storage maintenance creates and upgrades them. Chat, projection catch-up, publication and search use DML and reads.
An upgrade verifies retained vectors before retiring the old physical layouts. Current source eligibility, scope, logical generation and history govern every read.

Adapters using reusable serving slots share immutable artifacts and at most two slots per exact source/provider, corpus, facets,
privacy/tenant and vector/index-semantic scope. Persist generation-to-serving bindings and membership in the selected DB. Names,
dimensions or history confer no query/reuse authority. ADR-161 owns inheritance receipts/current-only lifetime; all adapters implement
the same logical contract. Publication uses bounded DML on private successors. DDL, initial construction, reorganization and retirement
retain operator authority. Cross-process query custody precedes the snapshot and lasts through cleanup; reuse needs exclusive custody.
Readers, failed cleanup or unresolved effects block reclamation, never add slots. Evidence covers application SQL, resources, copies and
explicit rebuilds. Native VECTOR/ANN engines own internal algorithms; optional internal diagnostics are not an application-admission
prerequisite. Native correctness, currentness, custody and bounded application operations remain required.

Selected-DB Job/event intent and normalized records bind one maintenance owner per object set, separate from content publication.
Uncertainty reconciles retained intent with exact catalogs; existence/expiry grants no success or replay. General maintenance excludes
all work; recovery includes dynamic objects and unresolved intent. Preparation preserves promoted availability; retirement waits for
query/writer custody. Model/receipt/promotion authority is unchanged; incompatible selection cannot authorize re-embedding old data.
Validate engine/version/edition, extensions, dimensions, metric, algorithm and resources before dispatch. Unsupported pairings fail
visibly: no private DB, truncation, silent precision/algorithm change or unbounded exact-search fallback. ADR-161's pure planner seals
bounded host-validated index semantics without DB or maintenance authority. Online preparation avoids shutdown at the cost of DDL
authority, reconciliation and custody; acceptance admits no native recipe, resource envelope, extension, preview, engine profile or
release.

### Controlled preparation of plugin-declared record schemas

ADR-013 requires selected-adapter preparation/verification of exact ADR-150 fields, children and keys bound to instance/history,
artifact, declaration and compiler before activation. Discovery is inert; ordinary record sessions use DML only. No plugin SQL is
admitted. Separate operator authority and exclusive maintenance apply; active work postpones preparation. Managed operators may prepare
earlier. Under explicit maintenance custody, full canonical operator admission may acquire typed record-preparation input facts while
the ordinary profile is nonready. One coherent snapshot binds exact selected revision/history, one plugin's lifecycle and pending
activity. No ordinary fallback, effects or generic callbacks are admitted; the result is not DDL authority, and preparation rechecks its
exact inputs under maintenance custody. CLI/Web share readiness rules with distinct custody. Supervised Web may admit ADR-164's pending
native preparation handoff, not activation success. Reserve idle admission first; only the initiating response is exempt from
settlement. After response handling and proven shutdown, the exclusive native owner revalidates instance/history, plugin
source/artifact/declarations and preserved HTTP actor/Origin authority, then invokes shared preparation/activation once; never
substitute CLI authority. Unsupported Web refuses before effects with an actionable maintenance path. Success requires durable
activation and verified new-runtime correspondence; ambiguity grants no retry. Normalized intent, expected catalog objects and outcomes
remain in the selected DB. Partial DDL requires exact catalog reconciliation before retry; existence/expiry proves neither completion
nor replay authority. Historical declarations/tables survive uninstall. Recovery inventory and mutation guards retain exact objects and
unresolved intent; prefixes are not admission proof. Native fields/keys commit atomically with content, graph, events, current
projection and idempotency. Per-declaration custody/deferred activation admit no runtime or generic DDL, plugin-controlled restart,
private fallback or shared JSON/EAV writer.

An admitted native record preparation has no total-duration cutoff. Each adapter
can report verified work and honor a stop at a consistent boundary. Transactional
DDL rolls back its unfinished transaction. An implicitly committing engine settles
the current named object or grant with its journal before honoring a cooperative
stop. Following a crash, an explicit resume requires the original authority,
exclusive ownership, exact step intent and fresh catalog reconciliation. Exact
present effects can settle. An absent intended effect can be submitted only after
the previous database owner has settled and the complete relevant catalog and
journal admit that exact outstanding step. Contradictory evidence blocks further
effects. Per-step observations convey neither a durable receipt nor activation.
The GUI offers inspection and explicit recovery from the retained operation.

### Same-deployment restoration

Restore uses the same selected provider, destination and immutable store under ADR-174 maintenance or the personal native owner, without managed enrollment, transfer, cloning, downgrade or missing-tail recovery.
A protected anchor outside both the selected database and restored home payload holds only bounded restore custody. Missing or conflicting anchor state cannot be reconstructed from the candidate database.
Capture requires settled work and exclusive maintenance. Typed ports provide native exclusion, coherent export and schema/archive validation. Capture referenced files and non-secret configuration separately.
The manifest binds domains, exact selection/history and digests. A utility exit or home copy cannot prove them. External plugin DBs, vaults and independent trust retain their declared separate scope.

Restoration closes admission and binds backup, tail, target history and cutoff. Capture the complete current tail, including ADR-143
deletion exclusions; unavailable tail keeps recovery closed. Review newer/unresolved work without declaring effects undone. Verify
DB/object/configuration domains; restoration must not rewind a cohosted ID namespace. Append a canonical history transition retaining
the original initialization, backup provenance and disposition, then matching external anchor and boot admission. Runtime requires all
three to agree. Uncertainty stays closed; exact intent/receipt readback settles acknowledgement without repeating replacement or minting
a new history. READY in the anchor alone is insufficient; failed publication permits no rollback. ADR-173 reconfirmation remains.
Queued/routing/schedule receipts grant no replay; schedule resumption captures new intent.

Earlier backups require a trusted adapter-declared exact forward recovery route to the selected artifact/schema. Validate immutable bytes,
manifest and historical catalog against adapter declarations, never archive SQL. Typed ports bind source/prepared fingerprints,
transformations and retained admission. Preparation uses an exclusive recovery workspace, not another instance store. The canonical
receipt retains provenance without fabricated events/renumbering, preserving provider/destination/namespace/store/admitted revision.
No application/schema downgrade follows. Unknown or destructive routes fail before replacement; partial transformations retain custody without blind retry. This does not detect
every out-of-band same-history rollback or joint anchor/DB replay. Ordinary maintenance does not advance history; setup alone cannot
restore. A normal update may capture recovery, but restoration needs separate owner action and a demonstrated schema/artifact route, not
retained executables alone. Forward recovery replaces exact-revision-only restoration, requiring historical catalogs and tested
transformations.

### Engine and storage-owner independence

Engine admission proves version, transactions, ordering, namespace, recovery and migrations; connectivity or shared SQL syntax is
insufficient, and transactional DDL cannot be assumed. SQL Server requires one dedicated database per Core instance. ID and other apps
use separate databases on the same or another server. Native whole-database backup/restore replaces schema reconstruction. Separately
provisioned maintenance authority covers only that DB/recovery workspace; runtime gains no DDL/backup powers, and Branespace grants no
server-wide create/restore privilege. Other engines may cohost ID/Core with separately owned namespaces, credentials, privileges and
histories; prefixes alone do not isolate. ID retains its adapter and independent engine support; OIDC remains the boundary, with no
cross-owner joins, FKs or transactions.

SQL Server media uses a DBA-provisioned directory shared only by the Core OS account, SQL Server service and their existing
administrators. Host-local/server-local paths bind that directory; group/SID metadata is non-secret. Branespace creates no sharing
service, mount, login or broad SQL grant. The adapter verifies access and exact file custody, rejecting links, unexpected objects or
broader access without repairing the directory. Missing admission blocks required backup before replacement; row reconstruction is no
fallback. Stream temporary media in bounded chunks to the owner's private archive, without whole-file loads or arbitrary size ceilings.
Archive/anchor retain Core-only custody; native checksums and instance/history/schema validation remain required. Unknown outcomes
retain exact media and operation records without replay. Shared storage replaces custom row reconstruction/transfer services without
changing restoration, SQL privileges or qualification.

### One instance database and a separate file store

One selected database, including SQLite, holds all instance-owned relational data: message bodies, business documents, Memory revisions,
vectors, index generations, tombstones, receipts, checkpoints and migrations. Plugin-private means logical ownership and scoped access,
not another DB. This replaces ADR-013/121/156/158/161 separate custody and ADR-150 filesystem content. Adapters own native schema,
constraints, transactions and vector persistence/search; plugins retain field meaning, retention, ranking and behavior. Co-location
grants no raw Core SQL, cross-plugin read or shared writer; never retarget legacy private-SQL facets at Core. Source/version, space,
history/generation integrity, authorization, deletion and projection freshness remain mandatory. Co-location changes neither
transactions nor dispatch, receipt, promotion or uncertain-outcome state machines.

PDFs, images, videos, uploads and generated bytes stay in a dedicated file store; their identities, metadata, relations and lifecycle
stay in the DB. A future separately selected remote store is possible, not implemented. File/DB effects still require reconciliation; no
large-file BLOB or cloud implementation follows.

Relational models use at least third normal form (3NF), with equivalent candidate keys, typed relationships, FKs, uniqueness and domain constraints across five engines. Serialized documents or key/value substitutes cannot hide entities.
Immutable event envelopes, exact encodings and opaque values retain their contracts, not replace relational integrity. Events remain canonical; normalized projections remain rebuildable.
Denormalization names canonical inputs and rebuild semantics. SQL custody transfers no feature behavior.

ADR-121 Memory coordination uses OS shared/exclusive file locks, not independent SQLite databases. Provider-before-scope exclusion,
private persistent identity, process-death release and post-wait admission apply. Files hold no corpus/permission state. Native corpus
transactions still own generation predicates and writes. One code generation per home is required; mixed old/new processes and rewriting
old lock files are unsupported.

Bindings, vaults, device keys, executables, locks and rebuildable caches retain infrastructure custody, never application records/effect
ledgers. External plugin DBs need explicit owner/connection/location, secret references and capability/effect policy. Core selection
grants no external engine, access, business, mirroring or disclosure authority. ADR-154 retains record-owner switching without mirrors,
fallback or cross-owner transactions; external owners manage schema without new external DDL or generic DB grants. Calling managed state
external evades no custody. Unavailable storage/vector support permits no SQLite fallback.

Fresh databases and a dev reset when ready are approved, without legacy import, shims or development-data preservation; no other
deployment may be wiped, and existing split stores are not certified conformant. Each adapter proves its version/features. Current
backup/restore preserves identity, exact vectors, tombstones and uncertainty without replay/re-embedding. Backups identify DB, files and
independent trust custody; recognized restored history remains fenced.

### Package boundary and precedence

The kernel owns neutral primitives, ports and rules. App composition selects providers. Native DB code belongs only in `branespace.data_layer` or admitted infrastructure. Bootstrap owns setup, binding and credentials and excludes integrations.

- ADR-001 specifies plain SQL, `BEGIN IMMEDIATE` and atomic forward migrations for SQLite. Other adapters own checksummed forward migration and recovery without assuming DDL rollback.
- ADR-002 keeps canonical events append-only. SQLite triggers remain valid. Each adapter enforces append-only and committed-prefix semantics.
- ADR-010 grants persist through the selected adapter. Local authority, exact tuple, lifecycle, CLI-only generic mutation, registered risk and fixed recovery remain unchanged.
- ADR-013 confines ordinary plugin changes to their logically owned data through admitted storage contracts. Infrastructure owns native migrations. Plugin SQL excludes shared Core and other-plugin tables.
- ADR-016 governs feature loading and activation. Startup storage has an independent pre-Core lifecycle outside feature activation and deactivation.
- ADR-143 preserves known deletion exclusions across recognized restores. The existing owner needs separate current-history admission to clean up old history.

## Consequences

One canonical Core store requires conformant engines, recoverable startup and explicit operator authority.
