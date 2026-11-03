# Platform-wide operation-owned database access: proposed plan

Status: **Owner-approved for R&D implementation on 2026-10-31.**
The owner's approval authorizes the work; Accepted ADRs remain architecture authority.
Date: 2026-10-31. Mode: R&D, not release qualification.

## Approved direction

Make the host operation own database access at explicit authority and durability
boundaries. Nested validators consume the same immutable facts; they do not open
sessions or independently reacquire those facts. The selected storage adapter
provides closed, bounded acquisitions and fixed atomic commands. Fresh database
observations still precede consequential effects and disclosures.

Use the existing selected runtime, connection pool, raw-fact retention and OAuth
journals. Consolidate their lifetimes instead of adding another cache or service.
Apply the same semantics to SQLite, PostgreSQL, MySQL, Oracle and SQL Server.
Feature-plugin APIs and logical ownership remain intact. The startup storage
contract changes in place under exact pre-release API admission.

The [platform access inventory](platform-db-access-inventory.md) is part of this
proposal. It maps existing operation owners, shared benefits, concrete integration
work, bounded components to preserve and independently owned/deferred behavior.
It covers semantic/indexing, Memory, Agent/model/tool, context assembly,
plugin-record/configuration, managed admission, channels, Shell/CLI, inspection
and maintenance paths. It is source evidence, not a new
performance measurement or a claim that every family is already efficient.

The numerical prototype remains the measured direct protected-resource operation,
both with a fresh token and with automatic refresh. Early proof also includes a
non-OAuth composite observation (onboarding), a page-wide integrity acquisition
(plugin records), and preservation of an admitted Memory/relevance DB callback.
These exercise different access shapes before broad migration. Agent/MCP owners
retain their additional authority; they must not inherit a weaker direct-call gate.

The shared infrastructure is implemented once per adapter. Existing operation
owners adopt it where needed; individual screens, CLI commands and plugins are
not separate redesign projects. The inventory identifies repeated phases,
per-item read fan-out inside one snapshot, and repeated writes as distinct work.
An efficient connection pool alone resolves none of the latter two. OAuth is one
workstream and acceptance row, not the completion criterion for the platform.

## What this plan can honestly promise

The design gives each remaining execution an explicit owner and purpose, with
three write commits for a normal protected read and eight when refresh is needed.
It cannot honestly promise six total SQL statements while retaining the current
OAuth custody, event and recovery contract.

The following are **derived SQLite design estimates, not measured results or a
universal native-driver ceiling**. They are the first implementation acceptance
candidates; deviations require a named cause and design review, not a silently
increased budget. An intermediate reduction does not finish the work.

| Successful warm operation | Read SQL | DML execute calls | BEGIN / COMMIT | Necessary timeout adjustments | executemany calls | Execution submissions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Protected read, fresh token | 17 | 12 | 6 | 6 | 0 | **41** |
| Protected read including refresh | 40 | 33 | 16 | 16 | 2 | **107** |

R&D reconciliation, 2026-11-01: the enabled common route uses **18/42 logical
read observations**, while preserving **12/33 DML executions** and **three/eight
commits**. Review identified one observation omitted from both estimates: the
initial typed-entry acquisition that decides whether refresh is required. The
refresh path additionally observes the newly committed credential/source facts
before adopting them for the resource operation. These are distinct boundaries;
neither is a nested consumer rereading the same acquisition. The original estimate
table remains above for comparison. The [execution ledger](platform-db-execution.md)
records the exact no-overlay application measurement, its 47/112 execute calls
plus zero/two batches, and five counted first-use connection-profile commands.
The final shared pool correction is included; both product actions open two
pooled transports and reuse them thereafter. Source manifest
`280a3c6d9b94541977d5389e1c2743ca3695faebfe2d130129865a22d48f81f7`
is unchanged throughout both measurements. All five engines passed the focused
functional and custody gates before activation; physical counts above are SQLite
measurements, not inferred native-engine totals. No warm-repeat measurement is
claimed by subtracting the five startup commands.

“Warm” means that the selected runtime/pool is already admitted. A new operation's
first selector and payload acquisition is still included: operation-owned memory
starts empty. The estimates depend on the new closed acquisition meeting its
budget for that initial load; extra selector queries must be counted. Only genuine
one-time runtime/connection admission can be reported as separate startup work.

The second row means **105 execute calls plus two executemany calls**. The fresh
row is 17 reads + 12 writes + six transaction controls + six timeout adjustments.
The refresh row adds 23 reads + 21 writes + ten controls + ten timeout adjustments
+ two batches. Cold runtime/connection admission must be measured and reported
separately; it may not be hidden in fixture setup for a cold-start claim.

These estimates retain public getter/response admissions and separately durable
candidate validation. They do not assume all remaining check sites are
intrinsically minimal. Further removal needs an explicit boundary argument.
The full refresh still costs appreciably more than a dozen calls: 40 reads,
33 mutation statements, 16 transaction controls and 16 timeout adjustments are
an inspectable plan, not a claim that 107 is an architectural lower bound.

For every engine, enforce the same logical budget reconciled above: 18/42 bounded
observations, three/eight write commits, the same canonical rows, and no nested per-consumer
acquisitions. Before converting the whole workflow, establish an adapter-specific
physical budget for read controls, writer admission, native witnesses, resets and
fetching. A fixed operation can need two set queries on an engine where one large
query produces a poor plan; any such exception must be bounded, measured and
included in its budget. No adapter passes by inheriting SQLite's count on paper.

Count separately:

- Python execution submissions, including execute, executemany and executescript;
- SQL statements inside batches/routines, transaction controls and actual commits;
- batch row counts, canonical events, projection rows and invalidation-trigger work;
- fetch calls/bytes and native request/response legs when readily measurable;
- physical connections opened, leases and any lease held during an effect.

The current reference is 588 execute + four batches, 193 reads, 92 BEGIN calls,
eight commits, 84 read-snapshot rollbacks, 12 savepoint pairs and 126 PRAGMAs.
There are also 223 fetch calls. SQLite has no network round trips. These categories
must not be conflated. [Measured report](oauth-call-reduction-2026-10-31.md)

## The architectural correction

### 1. Retain storage admission at its proper lifetime

The selected runtime already owns bounded pooled transports. It should also own
its validated structural profile: exact provider/API artifact, destination,
physical namespace, runtime principal/roles, initialization, history, installed
schema/profile and structural generation.

Audit catalogs, grants, triggers and layouts at initial admission and after a
structural-generation change. Do not repeat that audit on every ordinary read.
A cheap, fresh boundary acquisition still proves the selected identity, history,
ready generation and relevant currentness checkpoint.

This is conditional on closing a concrete gap: every supported migration, DB
privilege/role change, mutation-guard change, dynamic record layout and online
vector preparation must participate in the existing maintenance protocol.
Kernel permission grant/revoke is ordinary data mutation, not DB privilege DDL.

Reuse `core_schema_current` and existing maintenance custody for global Core
schema, privilege and layout changes: publish non-ready state before the relevant
nontransactional DDL, verify the complete result, then publish a new ready
generation. Short read custody must intersect that maintenance barrier. An old
MVCC snapshot cannot certify that maintenance has not started.

Online vector preparation is a different, already accepted case. Preserve
ADR-175/161's object-set custody: a private successor may be prepared while the
old promoted generation continues serving. Track scoped object/profile changes
and their admission evidence without marking the unaffected Core store globally
non-ready. OAuth depends on its Core authority profile, not an unrelated vector
successor's readiness. Global role/guard changes cannot be disguised as scoped
object preparation. Until each engine proves both kinds of ordering and complete
invalidation coverage, its expensive profile audit cannot simply be removed.

This does not extend the trust claim to hostile DBA edits or arbitrary rollback
of a database and its counters. Existing physical/history/external-anchor custody
remains necessary. Failed or changed admission retires observations and prevents
new effects; it never falls back to another store.

### 2. Give raw facts an operation lifetime, authority a boundary lifetime

Retain detached typed facts in the existing operation owner, partitioned by
actual dependency: storage admission, active package/runtime, permission facts,
connection/registration/default selection, authorization/credential/recipient
facts, and this invocation's current journal record.

Retained material includes exact selector identities and canonical provenance.
It contains no reusable allow/deny decision, secret, SQL handle, transaction,
lock, writable repository or provider callback. Selected-owner retention remains
bounded; closing/replacing the owner discards it. Facts from an unfinished or
uncertain writer are never published as committed observations.

At each named boundary, one fixed adapter acquisition obtains a **fresh complete
checkpoint plus any required payload**. It must not turn into a cheap probe
followed by a loop of independent getters. An unchanged protected checkpoint
permits reuse of previously validated raw facts; policy, clock, runtime and
operation-state checks run again locally.

Reuse existing MySQL/Oracle/SQL Server committed-change clocks. Add equivalent
protected committed-change evidence for SQLite and PostgreSQL. Event MAX(sequence)
alone is insufficient: projection-only changes, deletes and raw corruption inside
the supported runtime boundary must invalidate retained values too.

Start conservatively with complete global change evidence and existing exact
component heads. A component head is usable only after its mutation coverage is
proved; an unchanged canonical event id does not prove its mutable projection
was untouched. When a global revision changes and a component has no complete
head, reacquire and validate that component. Do not infer an owned write left all
other cached facts current. No new generic per-object revision framework is
proposed. A small enumerated family head is justified only by demonstrated
unrelated-write invalidation, complete writer coverage and a separate cost check.

Reacquisition refreshes evidence, never the operation's authority baseline.
Compare contract-bound source/default/registration/generation/recipient/invocation
identities with the operation's sealed expectations. Only an independently
acknowledged owned transition can advance its corresponding expected state under
the existing rule, such as same-binding refresh advancing the credential revision.
Ordinary grants follow ADR-010's current policy; do not invent unchanged-grant-
revision requirements where the contract does not bind one. Refresh's explicitly
pinned maintenance-grant revision remains pinned.

Cold/changed facts still validate canonical records against projections, including
malformed canonical-only candidates, exact full keys, revocations, missing graph
edges and duplicate witnesses. Missing or contradictory evidence fails closed.
Notifications can mark memory dirty promptly; only fresh database-backed evidence
can establish cross-process currency. There is no TTL-based authorization.

Two mutation proofs stay separate: a committed revision detects other-process
changes; the original native transaction witness detects callback writes followed
by rollback, transaction replacement and session-context changes. A committed
counter that rolls back cannot replace the latter.

### 3. Separate closed acquisitions from arbitrary callback phases

Introduce an explicit closed acquisition behind the existing storage port. It
executes fixed adapter queries, validates bounded records, cleans the snapshot
and lease, and returns detached facts. It does not expose repositories or invoke
application/plugin callbacks. Permission and OAuth facts join the same acquisition.

Its observation point is the engine's actual statement/snapshot visibility cut,
not the wall-clock time of the last SELECT. Each closed acquisition starts a new
coherent observation; it cannot reuse an older MVCC snapshot and call its last
query fresh. Local pure policy validation uses that observation immediately.
If an acquisition requires a later fresh confirmation to preserve its contract,
that confirmation must be explicit and budgeted. A second generic confirmation
must not be added mechanically to a path without an intervening callback, effect
or older reused snapshot.

Generic callback-bearing phases keep their original checkpoint/confirmation
contract. Public prepare and invoke remain separate admissions when a caller can
hold a prepared value. A closed observation is invalid for a later effect after
returning to plugin code, another external operation, waiting/yielding, deadline
expiry, owner closure or a relevant mutation. It is not a transferable permit.

Read-only single-statement snapshots can avoid explicit BEGIN/ROLLBACK on engines
where the exact isolation/profile proves coherence. SQL Server's current profile
requires explicit SNAPSHOT controls; do not silently assume READ_COMMITTED_SNAPSHOT.
Keep the appropriate short native transaction and count its controls. Never
replace coherent multi-query reads with unrelated autocommit SELECTs.

The original local/runtime/one-use guards remain callable at every nested step,
but cannot open storage. Only the named boundary owner acquires current facts.

### 4. Make each durable transition one fixed command

Acquire the existing serialized Core writer before authoritative reads. Load or
validate the complete facts once, run pure host/domain validation, then append
canonical events and apply the final projection deltas atomically. Journal,
permission and parent validators consume those facts without SQL.

For a closed command that owns the whole transaction, an error aborts that whole
transaction. Remove nested savepoints whose only purpose was protecting fragments
of that same command. General repository/savepoint APIs remain available elsewhere.
Do not run plugin callbacks, network, vault or provider work inside this writer.

Apply event transitions to private reducer state in canonical order, validating
intermediate invariants in memory. Persist the final changed row once per table/key
per command. Bulk append that command's events and graph rows where native adapters
can preserve exact sequence, CAS, constraints and failure behavior. Do not merge
commands across an external effect or separately meaningful recovery state.

After commit, independently read the exact committed receipt and current authority
together. This one acknowledgement acquisition replaces separate journal, history
and authority rereads. Keep the receipt result distinct from policy: a proven
commit followed by revoked authority is not an aborted write. Withhold the next
effect/release and retain the actual durable outcome. Preserve the expected marker:
a newer record is not an acknowledgement of the caller's older state. An unknown
commit retires its writer;
absence of a receipt does not prove abort and permits no automatic mutation retry.

The refresh change needs an explicit proof: today's five refresh transitions
perform their second read as an independent **precommit** confirmation. The new
closed writer uses fresh facts under existing write exclusion, pure validation
and the original rollback-sensitive native witness; it then performs one
**postcommit** acknowledgement. The 40-read estimate substitutes those five
reads, rather than retaining both. If an engine still needs precommit confirmation,
count it and revise the physical budget before conversion. Preserve independently
durable candidate eligibility; do not merge it into publication to save a commit.

Normalized response handling also needs an explicit split. Produce bounded
canonical bytes and a pure scan/commitment result without a database writer or
provider callback. Keep its host-only, operation-affine custody until the owner
validates it under fresh settlement facts. The current scanner's reflection
callback can itself open a writer; it must not be called unchanged inside the
new writer. The owner selects either the normal success command or the existing
reflection-rejection/invalidation command, retaining exact recipient invalidation
and outcome_unknown semantics. Agent settlement uses its separate authority.

The set-write budget is concrete:

| Transition | Canonical event rows retained | Target mutation execute groups | Batches | Commits |
| --- | ---: | ---: | ---: | ---: |
| Refresh reservation | 5 | 7: events, branes, relations, operation, effect, custody, head | 2: participants, adjacency | 1 |
| Refresh dispatch | 1 | 3: events, effect, head | 0 | 1 |
| Refresh result trace | 1 | 3: events, effect, head | 0 | 1 |
| Candidate custody and validation | 2 | 4: events, custody, validation, head | 0 | 1 |
| Refresh publication and settlement | 5 | 4: events, custody, operation, head | 0 | 1 |
| Direct reservation | 1 | 4 existing groups | 0 | 1 |
| Direct dispatch | 1 | 4 existing groups | 0 | 1 |
| Direct settlement | 1 | 4 existing groups | 0 | 1 |
| **Total** | **17** | **33** | **2** | **8** |

The current 61 mutation executions can first become 46 by removing 14 repeated
ceremony-head writes and one intermediate operation projection write. Fixed
multirow operations then target 33 executions and two batches without removing
canonical or graph rows. Stopping at projection consolidation alone is an
intermediate result of about 118 execute + four batches, not the proposed finish.

### 5. Make connection configuration an owned invariant

The pool owns session settings. Closed operations use known profiles and typed
bounded timeout changes. Ordinary borrowers cannot mutate those settings behind
the owner's back; a legacy/raw escape dirties or discards that transport.

Remove unconditional per-checkout resets only after this ownership is enforced.
Keep required lock-budget changes and restore them in the same owner; the SQLite
budget deliberately retains two timeout adjustments per writer. A connection
profile mismatch, leaked transaction, failed cleanup or unknown state retires the
transport. Preserve reserved confirmation capacity and the selected-runtime pool
bound. Target zero new physical connections after warm-up, independent of helper
count; concurrency remains subject to the existing bounded pool.

## Exact authority schedule for the direct operation

One public preparation observation remains. The following replaces the 20
protocol currentness invocations with ten standalone observations and checks
inside the three writers/acknowledgements. No transaction or lease spans the
external operations separating these rows.

| Boundary | Where fresh authority is acquired | What nested checks reuse |
| --- | --- | --- |
| Reservation and provider-context entry | Reservation writer; independent committed acknowledgement also checks current authority | Context construction and immediate host setup |
| Public endpoint property | One standalone observation | Local immutable projection validation |
| Public marker entry, before preparation DNS | One standalone observation | Immediately nested transport preparation |
| After preparation DNS and dispatch marker | Dispatch writer checks current facts; independent acknowledgement validates marker and authority | Post-DNS validation and post-marker check |
| Transport entry before its DNS recheck | One standalone observation | Immediately nested pre-DNS check |
| After DNS, before TLS | One standalone observation | Exact address consumption |
| After TLS, before final DNS recheck | One standalone observation | Local pin/lifetime checks |
| After final DNS, before vault access | One standalone observation | Transport, context, bearer and vault-entry validation |
| After vault access, before token release | One standalone observation | Vault-exit and bearer-custody validation |
| Immediately before authenticated send | One standalone observation | Bounded request construction checks; no provider reentry |
| After response, before raw bytes return | One standalone observation | Private receive/reflection checks |
| Public raw-response admission | One standalone observation | Exact raw-response identity matching |
| After provider parsing, before successful release | Success writer checks fresh facts and normalized admission; independent committed acknowledgement precedes disclosure | Pure bounded response validation and journal checks |

Thus 1 preparation + 10 standalone + 3 writer reads + 3 acknowledgements =
17 read acquisitions. Keep public endpoint/raw-admission boundaries because plugin
code can run between calls. The public token accessor never receives authority
that can be reused after returning to provider code. Agent normalization keeps
its distinct Agent settlement authority and is covered by its own tests/budget.

Refresh adds its separate maintenance grant and 23 budgeted reads: two preview
acquisitions, ten proposed writer/acknowledgement acquisitions across five commits
(with the explicit precommit-to-postcommit substitution above), two
old-token vault checks, six token-transport checks, and three candidate-vault
checks. Their existing one-read implementations cannot simply be called duplicate.
Each remains listed until a concrete continuation proof justifies merging it.
Refresh never widens scopes, regrants maintenance permission or retries after 401.

Revocation visible in the boundary's fresh observation prevents the next protected
action/release. A revocation can race after that observation and before I/O; without
holding exclusion across I/O, instantaneous prevention cannot be promised. The
operation proceeds directly through bounded host code to the action, and the next
boundary checks again. Possible dispatch followed by revocation cannot become
known-no-effect or authorize replay. Preserve the existing disconnect-after-marker
exception for that exact held credential use; it is not a general exemption from
ordinary permission revocation.

## Database and plugin boundaries

The application owns orchestration; pure validators own policy; selected adapters
own SQL, consistency, projection maintenance and native resources. The kernel
retains existing neutral ports and invariants. No generic kernel transaction
or cache framework is justified by this task, and no OAuth mechanics move there.

Remove reliance on application imports/type tests of concrete DAL observation
classes in this path. Use the admitted port's opaque observation/command contract.
Storage methods must describe actual consumed facts, not accept arbitrary SQL or
an untyped global bag. New required storage behavior participates in exact API
admission; stale startup packages fail before import, without a bundled fallback.

Ordinary feature plugins retain their typed contexts, capabilities, events,
records and scoped storage interfaces. They cannot obtain checkpoints as authority,
access other plugins' facts, commit a host transaction or close the shared pool.
Installed applications remain independent consumers of those kernel-mediated
interfaces. Dynamic plugin records must join invalidation coverage explicitly.
An independently authorized external plugin database retains its own owner,
transactions and freshness proof; a Core checkpoint cannot attest external data.

Instance-owned plugin data, including private Memory and vectors, already belongs
in the selected database under ADR-175. Logical plugin ownership does not imply a
separate physical store. Authority-local projection maintenance also keeps its
logical owner; only explicitly external storage is outside the selected DB.
Deferred/inert plugin contracts are not live performance scenarios.

Admitted synchronous database-only callbacks are a separate case from arbitrary
plugin execution. Existing Memory/relevance scoped callbacks intentionally hold
their short snapshot/transaction and retain their callback guards, authority
bracketing and serving-slot custody. They do not automatically inherit the closed
OAuth acquisition shortcut. No lease may escape between callbacks or span model,
network, vault or native-preparation work. Contract-specific local file custody,
such as artifact import's exclusion against deletion, remains unchanged pending
its own proof; the plan introduces no blanket filesystem-lifetime rewrite.

| Adapter | Required implementation work |
| --- | --- |
| SQLite | Protected cross-process committed-change proof; retain authorizer/local rollback witness; closed single-statement snapshot; enforced session-profile ownership; fixed multirow DML |
| PostgreSQL | Equivalent committed-change proof; retain native transaction/rollback counters and writer gate; closed acquisitions and native set writes |
| MySQL | Reuse protected clock; move repeated grant/layout/trigger auditing to generation-bound admission; preserve native session mutation/context checks and exact keys |
| Oracle | Reuse revision/SCN evidence; retain native transaction/STEP_ID witness; generation-bound eligibility; bounded CLOB-safe acquisitions and native set writes; keep a measured two-query plan where needed |
| SQL Server | Reuse committed/session clocks; extend proved profile custody across leases only with generation proof; preserve SNAPSHOT isolation, exact context and writer exclusion; bounded set writes |

## Architecture approval work

The governing anchors are Accepted [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md),
[ADR-160](../../adr/decisions/governance/ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md),
its [existing companion](../../adr/companions/2026-09-06-oauth-authorization-v1-contract.md),
and [ADR-010](../../adr/decisions/governance/ADR-010-durable-permission-grant-registry.md).

After approval, amend ADR-175 in place to distinguish detached operation facts
from lease-bound native views, define complete checkpoint/profile-generation
custody, and specify closed acquisition/command observation points. Existing
callback-phase and uncertain-outcome requirements remain.

Amend ADR-160 and its existing companion in place to record the boundary schedule,
revocation observation semantics and merging of normalized admission with the
success writer. Preserve token-release, post-marker, pre-send, raw-response,
recipient, scope and recovery requirements. ADR-010's grant identity/risk/lifecycle
semantics do not change. Update the Decision Spine, reciprocal metadata where
needed and executable architecture invariants in the same implementation change.
No new numbered ADR or second normative companion is proposed. This plan itself
is non-authoritative, and no Accepted decision is amended during this review.
Other inventory owners retain their own Accepted decisions. Infrastructure
substitution with identical semantics needs no new ADR. If integration changes
their authority schedule, durability or callback custody, review a bounded
amendment to that owner's existing anchor first; the OAuth amendment does not
authorize changes to unrelated state machines.

## Implementation sequence and review gates

1. **Platform baseline and scope.** Use the inventory to capture representative
   driver counts before changing shared infrastructure, prioritizing Shell/CLI,
   indexing, Memory, record pages, Agent/tool, scheduling and OAuth. Baseline each
   remaining owner before its integration. Keep already bounded components and
   external/deferred scope explicit; source observations are not measured savings.
2. **Contract and cost proof.** After owner approval, land the bounded ADR/port
   changes with the boundary table and mutation/profile coverage inventory.
   Implement one closed acquisition and the multi-event refresh reservation in a
   disposable slice, including five event rows, three branes, two relations,
   participant/adjacency batches, sequence mapping and exact CAS. A trivial
   one-event writer cannot establish this cost model. Prove coherence, admission
   and actual physical cost on all five engines before
   broad caller conversion. Also exercise onboarding's composite observation,
   record page integrity and an existing scoped Memory/relevance DB callback, as
   specified in the inventory. Publish each engine's budget including native controls;
   if the design cannot meet the stated model, return the discrepancy for review.
3. **Shared foundation and owner migrations.** Establish profile-generation
   coverage, protected change evidence and connection-setting ownership once per
   adapter. Integrate existing relevance/Memory, Agent/model/tool and record/
   configuration owners in the inventory's dependency order. Convert the direct
   OAuth operation's boundaries through the same mechanisms. Batch repeated item
   retrieval within snapshots as well as reducing repeated phases. No silent
   slow adapter fallback or new nested getters remains in a completed path.
4. **Fixed writes.** Convert the three direct OAuth commands and five
   refresh commands; preserve all events, CAS and recovery states. Coalesce
   projection writes and then fixed multirow writes. Remove superseded duplicate
   observations, nested savepoints and profile audits from these closed paths.
   Other owners retain their own command, canonical-row and commit budgets.
5. **Adversarial and native verification.** Run the exact OAuth scenario with and
   without refresh, plus failures/races, on all five adapters. Verify every changed
   shared primitive and owner-specific query/command shape across the five engines,
   then a representative affected workflow per adapter. Reconcile counter
   totals against actual driver methods and statement/phase tables. Use one
   coherent source snapshot per comparable capture, including dependent fixtures.
6. **User-facing acceptance.** Measure cold Shell start, warm reload, idle polling,
   representative CLI inspection and an actual protected read. Attribute SQL to
   routes/commands and background work; setup is included when startup is the
   subject. Set explicit workload budgets from those traces; do not extrapolate
   the OAuth number. Compare all active inventory families against their budgets;
   a family cannot be declared complete from an assumed automatic benefit. Add
   unexpected work to the inventory with its owner and remedy before closure.

Each slice gets focused tests and the cheapest real-interface check first. Native
micro-proofs precede expensive full fixtures. No exhaustive suite, release
qualification, live-home reset, deployed-plugin update or compatibility repin is
part of this approval. Schema changes use the existing admitted migration/setup
path in disposable homes; there is no unreviewed live data destruction.

Required adversaries include cross-process grant revoke/regrant; principal/resource
scope changes; disabled/replaced plugins; changed/default-cleared connection;
registration and endpoint drift; token revision races; concurrent refresh or
disconnect; reflection; missing/altered projections and malformed canonical-only
records; deleted/recreated keys; history restoration; maintenance/role/layout
changes; concurrent online vector preparation with unaffected promoted queries
and OAuth reads still admitted; dirty pooled sessions; callback writes and savepoint
rollback; COMMIT/BEGIN replacement; lost commit acknowledgement; and owner closure.

Test every relevant boundary with mutation immediately before and after it.
Prove no OAuth lease spans handler, DNS/TLS/network, vault or provider parsing.
Preserve and independently test the admitted scoped database callbacks elsewhere.
Compare batched writes to canonical replay and old command semantics, including every
failure position. Measure row/byte work at increasing unrelated history sizes;
no hidden history scans or repeated full payload reconstruction may satisfy a
small call counter. Test closed observation failure without invoking a plugin.

Completion requires: all active inventory families have measured conformance or
explicit separate/deferred scope with verified Core-side behavior; all five
adapters implement the same semantics; physical budgets are independently
reconciled; plugin-boundary checks pass; uncertainty
and recovery are preserved; no extra deadline or permission is used to make tests
pass; and the user-facing measurements have their own explicit results. The
existing unrelated architecture/Agent-fixture failures must remain visible, not
be relabelled as passing or used to excuse a regression.

## Alternatives and review outcome

- Per-helper query deduplication is insufficient: it leaves phase multiplication.
- A whole-operation transaction would hold database custody across external work.
- A cached permission decision or notification-only invalidation misses revocation.
- One giant query can harm native plans; one procedure can conceal unchanged work.
- Merging candidate eligibility with publication would change recovery semantics.
- A generic revision/cache framework adds ownership and migration cost without a
  demonstrated need. Reuse the existing selected-owner mechanism first.

Independent reviews checked the authority schedule, adapter/currentness mechanisms
and arithmetic. They rejected a six-total-statement promise, retained both public
consumer admissions, preserved eight commits, identified maintenance-generation
coverage as a prerequisite, and distinguished SQLite estimates from native costs.
The assembled proposal then received a separate challenge pass. Corrections now
incorporated are: actual MVCC visibility rather than final-query time; no adopting
changed authority as a new baseline; pure response scanning separated from its
durable invalidation callback; explicit refresh confirmation substitution; warm
budgets including first-operation facts; a multi-event prototype; and scoped online
vector preparation preserving existing availability. These are implementation
proof obligations, not already implemented guarantees. No product source changed,
Accepted ADR changed, product test ran or native environment started for this plan.

The subsequent platform inventory adds operation-family integration and set-read
work that the OAuth-only proof did not cover. It also makes scoped DB callbacks,
instance-owned versus external plugin data, and cold/surface/background costs
explicit. Existing bounded projections and vector reuse are preservation targets,
not permission to label whole workflows efficient without measurements.
