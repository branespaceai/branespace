# SQLite vector representation feasibility

Date: 2026-10-30. Mode: disposable R&D. This is a representation and custody
screen under the [storage performance plan](storage-performance-plan-2026-10-30.md),
not an architecture decision or production implementation. SQLite exact reads
cannot establish native ANN filtering, retrieval quality, latency, recovery,
plugin-contract conformance, or another engine's behavior.

## Frozen experiment contract

The following contract is fixed before candidate implementation and execution.
Later result sections may report failures but must not revise these thresholds.

- Initial eligible corpus sizes: 256, 1,024 and 4,096 immutable, synthetic vectors.
  Each vector has 16 deterministic float32 components. No text, model or network
  is involved. Databases are fresh files under a temporary directory.
- Each size runs exactly 64 successive one-item publications. Initial build,
  ordinary publication, reclamation, and query are separate measurement windows.
  The full fixed sequence characterizes peak and amortized work even when an
  early publication establishes rejection; there is no rescue tuning or retry.
- Pin the initial generation and generation 32 until the sequence completes.
  Permit at most two pins and two outstanding staged/unknown generations. Excess
  admissions fail before writing. A pinned view cannot disappear or change.
- After the 64 publications, stage one vector and abandon it; then stage another
  vector and mark its outcome unknown. Neither enters any published view. Unknown
  state blocks further publication work until an independently defined resolution;
  this study supplies none. Reclamation preserves the unknown row and its record.
- Release pins and reclaim unused representation data. Initial and current
  generation IDs are logical view identities; physical representation differs.
  Publication records here are disposable derived metadata, not canonical events
  or effect receipts. Deleting unpinned metadata models representation reclamation
  only and does not authorize deletion of production history.
- Exact membership and original vector bytes are compared against a separate
  Python oracle built from the deterministic inputs. A warmed view is read twice;
  both reads must avoid vector payload acquisition. Exact ranking on those bytes
  is a local test oracle, not a prototype ANN implementation.

## Fixed candidates

| Candidate | Representation and policy |
| --- | --- |
| Isolated copies baseline | Each generation physically copies its complete base, then adds its delta. Reclaim unpinned old copies. |
| Shared versioned membership | Immutable payload rows carry an initially absent publication epoch; publishing a staged row assigns the next committed epoch. A generation pins that epoch. This append-only screen uses cutoff membership and no parent traversal. |
| Four immutable segments | Each publication inherits at most four segment references and adds a new one-item segment. A fifth segment forces a complete merge into one new segment. Segments shared by pinned views remain retained; unreferenced segments are reclaimed. |

The segment policy deliberately fixes both fan-out and compaction behavior before
measurement. Rejection applies to this exact simple policy; it does not reject
every possible segmented or hybrid design. The shared candidate covers immutable
appends only: arbitrary replacement/tombstone intervals and native filtering are
later gates, not inferred passes.

These private prototype methods do not implement `ProjectionStateStorageV1`.
That public API explicitly specifies copying at most 32 vectors in `seed_vectors`;
constant-time inheritance needs an explicit accepted contract change. No current
API is silently reinterpreted.

## Frozen rejection criteria

1. Every view contains exactly its oracle membership and bytes; staged, abandoned
   and unknown items never leak. Pin limits, pending limits, unknown fencing and
   reclamation retain their declared behavior.
2. An ordinary one-item publication may insert one new payload and update at most
   eight metadata rows, independent of the initial corpus size. It must not fetch
   or copy old payloads. Explicit segment compaction is measured separately but
   counts toward the sequence's total and amortized work.
3. Across 64 updates, payload insertions including compaction must not exceed
   four times the 64 new vectors. This is the fixed write-amplification screen;
   the initial build and intentional cleanup deletes are counted separately.
4. Query fan-out is at most four physical segments, with no generation-parent
   traversal. Warm reads return zero payload bytes from SQLite. Cold exact reads
   necessarily materialize the selected view and are reported separately.
5. After pin release/reclamation, payload rows are at most current membership
   plus the one explicitly retained unknown item. Derived live generation records
   are at most current + two pins + two outstanding operations. Their counts and
   all metadata writes are reported, not hidden behind a one-statement metric.
6. Measure SQLite VM steps and top-level statement dispatches for all windows.
   Ordinary publication and reclamation may not scan the existing corpus merely
   to discover that no old payload is eligible for cleanup. If measured VM work
   grows with N for otherwise identical delta/retained-view inputs, investigate
   and reject that acquisition/cleanup algorithm. No absolute latency claim is made.

Triggers count actual payload/metadata inserts, updates and deletes, including
`INSERT ... SELECT` copies. The wrapper counts fetched payload rows/bytes and
top-level dispatches; SQLite's progress handler counts VM instructions. VM steps
are engine/version-specific work evidence, not disk reads or network traffic.
Oracle verification is outside performance windows; its own work is not claimed
as production overhead. Reclamation is inside an explicitly reported window.

## Results

SQLite 3.50.4 completed all nine fixed cases. Exact membership, original bytes,
pinned views, staged/abandoned/unknown exclusion, capacity refusal, stale-base
refusal and unknown-operation fencing passed. The shared append-only candidate
passed this screen. The isolated baseline and the fixed four-segment merge policy
were rejected without changing any frozen threshold.

Payload insertions below include copies performed inside SQLite and segment
compaction. Initial construction, cleanup deletion, and the final custody cases
remain separately recorded.

| Initial vectors | Isolated inserts across 64 updates | Shared inserts | Segment inserts including compaction |
| ---: | ---: | ---: | ---: |
| 256 | 18,464 | 64 | 4,704 |
| 1,024 | 67,616 | 64 | 16,992 |
| 4,096 | 264,224 | 64 | 66,144 |

The shared candidate inserted exactly one payload per update. Its ordinary
publication work was 18,888 SQLite VM steps across 64 updates at every corpus
size; its reclamation windows totaled 6,756 steps at every size. This supports
constant work for the measured immutable-append operation and its cleanup,
not for arbitrary replacements, filters, native indexes, or physical I/O.

The four-segment candidate maintained fan-out at four but merged the whole
visible corpus every fourth publication. At 4,096 initial vectors, its largest
compaction copied 4,160 payloads and it inserted 1,033.5 payload rows per new
vector across the sequence. Its ordinary path also exceeded the eight-row
metadata-write bound when preparing a fifth segment. That exact merge policy
fails; moving copying out of the publication transaction did not remove it.

The isolated baseline copied the corpus for every publication. At 4,096 initial
vectors it inserted 4,128.5 payload rows per new vector. Its final unknown
generation also retained a complete private copy, exceeding this study's
current-membership-plus-one payload limit. These are results from a small
prototype of that representation, not a remeasurement of production indexing.

After pin release and reclamation, the shared and segmented candidates retained
321, 1,089 and 4,161 payloads respectively: current membership plus the one
unknown item. Each retained two live generation records. Warm reads in all
three candidates performed two metadata SELECTs, returned two metadata rows,
and returned no payload bytes. The baseline benefits from the same experimental
revision-keyed view cache; this does not claim that production warm queries
already behave that way.

The nine final cases took 9.509 seconds in total, including independent Python
oracle verification. This is harness execution time, not a latency acceptance
claim. Custody assertions clear the view cache before rereading pinned, staged,
unknown and reclaimed state, so retained bytes cannot hide broken physical
membership. The final source-matched run followed formatting and this stronger
cold-observation check; deterministic work results were unchanged. Earlier
reports remain available, and no frozen threshold changed.

The frozen pre-implementation document SHA-256 was
`e92731dbea495b2079c6859f5146f681aa316c844217beff00eef0e821799662`.
The final disposable report records per-source hashes and all counters at
`/private/tmp/branespace-vector-feasibility-2026-10-30.json`; the preserved first
run is `/private/tmp/branespace-vector-feasibility-2026-10-30-initial.json`.
The pre-cold-observation report is
`/private/tmp/branespace-vector-feasibility-2026-10-30-before-cold-custody.json`.
No fixture database survives its temporary-directory scope.

> Historical checkout note: the standalone `tests/integration/relevance/vector_feasibility` prototype harness referenced in the reproduction commands below is preserved in Git at commit `1778b7dd02a97a4777a2bdd3e2c492fc22899001`.

Executed verification:

```sh
.venv/bin/python -B -m tests.integration.relevance.vector_feasibility.screen \
  --output /private/tmp/branespace-vector-feasibility-2026-10-30.json
.venv/bin/python -B -m unittest tests.integration.relevance.vector_feasibility.test_screen
.venv/bin/ruff check tests/integration/relevance/vector_feasibility
.venv/bin/ruff format --check tests/integration/relevance/vector_feasibility
```

The screen completed; four regression tests passed; Ruff and formatting checks
passed. Regression coverage independently checks trigger accounting for
`INSERT ... SELECT` and rolled-back writes, pending capacity, stale-base refusal,
unknown-state preservation, pinned-view stability, warm-read payload avoidance,
and honest rejection of the copying policies.

No production strategy is selected. The shared candidate still needs replacement
and tombstone intervals, current-eligibility/authority changes, native PostgreSQL
and Oracle filtering, reclamation under actual operation receipts, public API
versioning, and selected-storage/plugin integration. Existing 4,096-item query
limits remain unchanged. No native ANN, additional engine, production admission,
or release gate was run or passed by this SQLite experiment.

## Frozen versioned membership extension

This extension is a separately named candidate, `shared_intervals_v2`. The
append-only candidate, its frozen contract, files, tests and recorded results
remain unchanged. This section is frozen before the extension's code or run.

Use the same 256, 1,024 and 4,096 initial source counts and 16-component synthetic
float32 payloads, independently in two exact `(owner, privacy)` namespaces.
Source IDs and version labels deliberately collide; payload bytes differ by
namespace. Unknown namespace combinations are rejected, never adopted.

Each namespace performs 64 one-source changes, interleaved with the other
namespace: for each of the first 16 sources, change `A -> B -> A -> tombstone -> A`.
This creates exactly four changes per source and exercises version replacement,
change-back, eligibility removal and restoration. Pin initial generation zero
and publication 32 in each namespace. The fixture supports at most two pinned
views and two pending operations per namespace. Each preparation consumes at most
64 changed-source feed entries; an oversized backlog is explicitly unsupported
in this screen, not silently truncated or newly supported by production.

Canonical-source test inputs advance a namespace-local monotonic revision before
index work. Publication seals that revision and exact base. Later source change
or a competing publication refuses the stale preparation. Query release requires
the current publication and exact current source revision. A canonical tombstone
therefore immediately fences stale release, even before index maintenance.
Historical membership inspection is an internal custody oracle, not permission
to disclose an obsolete version or an old generation.

Payloads are immutable under `(owner, privacy, source, version)`. Membership uses
published `[start_epoch, end_epoch)` intervals; replacement closes the prior
interval and opens another without rewriting historical membership. A monotonic
epoch, rather than value equality, distinguishes A-to-B-to-A. Current membership
counts are updated from the changed source's old/new presence; publication may
not count, fetch or copy the corpus.

Staging creates no published interval. Abandonment removes only the exact staged
references; unknown outcomes keep their references and fence further projection
work only in that namespace. Source writes remain independent. The other
namespace must continue to publish. A pinned interval and a pending/unknown
reference protect payloads from reclamation. Retiring a pin queues only sources
whose closed intervals that pin protected. Ordinary reclamation visits changed
sources, not all current sources. Content-free canonical history and real
effect receipts remain outside this representation prototype.

After 64 changes, separately test staged abandonment, source drift after stage,
competing staged publications, and an unknown operation. Retain unknown payloads
and records through pin release/reclamation. Verify old views by cold SQLite
reads so cache contents cannot conceal physical mutation. Warm current-release
reads must validate metadata before cache reuse and return no payload bytes.

Fixed extension rejection criteria:

- Exact namespace, version, payload, membership, source-revision and custody
  assertions must pass. Reusing a version label with different bytes fails.
- Per one-source canonical mutation + stage + publication: at most one new
  payload, zero old payload copies/fetches, and at most 24 metadata row writes.
  Ordinary reclamation has at most 16 metadata row writes per change. Pin-release
  reclamation is measured separately and proportional to affected retained
  sources. These are bounds for this screen's two-pin/two-pending regime.
- No ordinary publication/count query contains a corpus `COUNT` or reads a whole
  membership/payload table. Record SQLite VM steps and returned rows. Identical
  operation patterns must have identical aggregate VM work across the three
  corpus sizes, or fail pending investigation; this does not measure disk I/O.
- Query membership resolution uses one interval relation, with no parent-chain
  traversal or segment fan-out. Cold exact inspection may read its whole view;
  warm unchanged release must return zero payload bytes.
- After pin release, membership intervals are bounded by current membership,
  and payloads by current membership plus explicitly retained pending/unknown
  versions. No orphan version, abandoned reference or retired-pin metadata may
  remain. Live generation metadata is bounded by current + two pins + two pending
  operations per namespace. Outstanding source changes remain explicit.

No interval implementation or SQLite result selects a production strategy.
Native ANN, arbitrary source/backlog scale, actual permission/receipt semantics,
public API versioning, and all-engine integration remain separate gates.

## Versioned extension result

`shared_intervals_v2` is **rejected by its frozen immutable-label criterion**.
After an unreferenced B payload is reclaimed, the same B label can be staged with
different bytes. Both namespaces reproduce this at all three corpus sizes. The
experiment preserves the failed case and does not add a permanent vector-owned
version registry or weaken its criterion. Retained versions do reject conflicting
bytes. This distinction matters: reclamation erased the only comparison evidence.

The interval membership, tombstone/restore, A-to-B-to-A, exact namespace isolation,
old pinned cold reads, incremental counts, source-revision release fence,
staged/abandoned exclusion, stale-source/stale-base refusals and unknown custody
checks passed. An unknown operation in one namespace did not block the other
namespace or canonical source writes. Two warm unchanged release calls returned
six metadata rows in six dispatches and 126 SQLite VM steps, with zero vector
payload bytes returned. Source changes were checked before cache reuse.

The following observations are identical for N = 256, 1,024 and 4,096 **per
namespace**; each row covers 128 successful one-source publications across both
namespaces. Initialization, cold exact correctness oracles, exceptional custody
scenarios and final pin retirement are separate measurements.

| Work | Publication including canonical mutation | Ordinary reclamation |
| --- | ---: | ---: |
| Total SQLite VM steps | 105,056 | 46,245 |
| Peak VM steps per change | 1,004 | 474 |
| Amortized VM steps per change | 820.75 | 361.2890625 |
| Total SQL dispatches | 3,808 | 1,532 |
| Metadata row writes | 1,472 | 492 |
| Peak metadata row writes | 12, bound 24 | 5, bound 16 |
| Returned rows | 1,184 | 892 |
| New payload rows / bytes | 32 / 2,048 | 0 / 0 |
| Reclaimed payload rows / bytes | 0 / 0 | 32 / 2,048 |
| Old payload bytes returned | 0 | 0 |

An addressed existing version is compared with its supplied bytes inside SQLite;
no old blob is returned to Python. The counters measure returned bytes, logical
row writes and SQLite VM work, not disk I/O or a promise of no internal payload
reads. No ordinary path executes a corpus count or enumerates current membership.
The roughly 30 publication dispatches plus 12 cleanup dispatches per one-source
change are recorded costs of this disposable representation, not a production
SQL-call target or an optimized production implementation.

After pin retirement and reclamation, each namespace has exactly N membership
intervals. The namespace with an unknown operation has N+1 payloads, two
generation records, one pending reference and two explicit outstanding source
changes. The other has N payloads, one generation and no outstanding references
or changes. Both have zero dirty/held metadata. Final retirement costs 8,812 VM
steps and 163 metadata writes across the two namespaces, independent of N; its
work visits sources retained by the retired pins. Cold reads still reproduce the
current published membership after physical cleanup.

The extension contract was frozen at SHA-256
`9dd75c28a5071bd05f5e9578d12ff7f5ae31d890b0f7a5dd0c1101cd7a7baf78`.
The final matrix used SQLite 3.50.4 and completed in 5.456526 seconds including
exact oracles. This duration is merely the bounded local rehearsal cost. Raw
counts, failures and hashes of all imported experiment source files are in
`/private/tmp/branespace-vector-membership-feasibility-2026-10-30.json`.
The initial failure report is retained beside it with `-initial` in its name.
All databases were temporary and removed when their fixture scopes closed.

> Historical checkout note: the standalone `tests/integration/relevance/vector_feasibility` prototype harness referenced in the reproduction commands below is preserved in Git at commit `1778b7dd02a97a4777a2bdd3e2c492fc22899001`.

Executed verification:

```sh
.venv/bin/python -B -m tests.integration.relevance.vector_feasibility.versioned_screen \
  --output /private/tmp/branespace-vector-membership-feasibility-2026-10-30.json
.venv/bin/python -B -m unittest \
  tests.integration.relevance.vector_feasibility.test_screen \
  tests.integration.relevance.vector_feasibility.test_versioned
.venv/bin/ruff check tests/integration/relevance/vector_feasibility
.venv/bin/ruff format --check tests/integration/relevance/vector_feasibility
```

Nine focused tests passed, including all four unchanged append-only tests. Five
extension tests cover cold pinned replacement/tombstone views, source fencing
before warm cache reuse, backlog refusal preserving source changes, unknown
custody against a competing staged operation, and honest recording of the
reclaimed-label failure. Ruff and formatting checks passed. Passing regression
tests mean that the experiment and its rejection are reproducible; they do not
mean the rejected candidate passes its feasibility gate.

## Existing identity boundary and frozen artifact extension

The v2 failure does not prove that shared physical storage is impossible. Its
`source version = permanent vector output` assumption was stronger than the
existing contract. Canonical identity binds source content: `ObjectId.from_bytes`
hashes source bytes in `branespace/kernel/domain/substrate/objects.py:43`; record
replacement creates a new version brane and immutable content binding in
`branespace/app/services/extensions/domain_records/commands.py:559`. Message and
record capture supplies these exact identities at
`branespace/app/services/relevance/persistence/vector_sources.py:75`.

`SelectedProjectionStateController.publish_vectors` validates those captured
source identities and the dispatched operation at
`branespace/app/services/relevance/persistence/provider_state.py:404`. It does not
receive a canonical output-vector digest. Current vector-byte conflict checks
are Job-scoped: message lookup includes `v.job_id=?` at
`branespace/data_layer/sqlite/relevance/vectors/store.py:48`; record lookup does
the same at `branespace/data_layer/sqlite/relevance/vectors/records.py:49`.
The public query contract returns original generation values, not a promise of
bitwise-identical regenerated values across Jobs.

Neither the closed embedding invocation fields at
`branespace/kernel/domain/models/model_embedding_invocations.py:64` nor the closed
maintenance receipt at
`branespace/app/services/relevance/maintenance/worker_protocol.py:99` provides an
output digest. The source batch digest is computed before embedding at
`branespace/app/services/relevance/maintenance/materialization.py:253`.
`ModelEmbeddingVectorSpace` is explicitly content-free at
`branespace/kernel/domain/models/model_embedding.py:153`. Canonical source proof
therefore cannot be used as proof that arbitrary vector bytes are authorized or
that regeneration must reproduce an earlier vector exactly.

Freeze a distinct candidate, `shared_artifacts_v3`, before coding it. Keep v2
source, regression and negative evidence unchanged. V3 uses the same interval
and custody machinery, but separates canonical source identity from derived
artifact identity. A derived artifact ID hashes exact vector bytes **and** exact
namespace, source ID/version/content-object ID, vector-space identity and facet
identity. These hashes are internal projection keys, not new canonical objects
or authorization receipts. The fixture models already-admitted source and output
inputs; it does not authenticate a model response or implement actual effect
receipts. Lexical terms remain empty and the vector space/facet are fixed in this
bounded screen.

The trusted canonical fixture supplies a source-version/content binding
independently of vector storage; it represents the existing host-captured input
contract. Staging rejects a mismatching canonical content reference or a false
artifact ID, even after previous artifact bytes were reclaimed. It may admit
different vector bytes for the same canonical source in a **new** publication,
under a different derived artifact ID. A retained old publication keeps its
original exact artifact bytes. Repeating publication of the same operation still
fails; unknown operations still fence projection work. This is a correction of
the candidate's identity model, not a relaxation or reclassification of v2's
failed criterion.

Repeat N=256/1,024/4,096, two exact namespaces, 64 one-source changes per namespace,
pins at zero/32 and cold physical checks using v2's fixed dataset. Keep bounds of
24 ordinary metadata writes, 16 cleanup metadata writes, at most one new payload
per change and no old vector bytes returned. Aggregate ordinary and cleanup VM
work must again be identical across N. Include artifact metadata row writes and
deletes; do not retain a permanent vector-output identity registry.

Additionally reject on any of these failures: changed bytes accepted under an
old artifact ID after reclamation; mismatched source-content binding accepted;
cross-namespace artifact transplant accepted; changed space/facet accepted;
regeneration overwrites an old pinned artifact; stage/abandon/stale/unknown
custody failure; or final artifact metadata/payloads exceeding current membership
plus exact pinned/pending custody. Final pin release must reclaim old artifacts
and leave only current plus unknown references, with no orphan metadata. Record
warm release, peak/amortized work and dispatches. No native ANN, production
admission, arbitrary backlog, permission implementation or API change is implied
by this local screen.

## Artifact extension result

`shared_artifacts_v3` **survives this bounded SQLite representation/custody
screen**. V2 remains rejected under its original rule. V3 rejects changed bytes
under a reclaimed artifact ID, mismatching canonical content references,
cross-namespace artifact transplantation, and changed vector-space/facet facts.
It admits different output bytes for the same canonical source under distinct
derived identities in later publications, preserves the old pinned bytes through
physical reads, and reclaims them only after custody ends. Unknown operations
remain unknown and prevent competing publication in their namespace.

Ordinary work is identical at all three N values. Across 128 successful
one-source changes, v3 performs 109,248 publication VM steps (peak 1,072,
amortized 853.5) and 48,605 cleanup VM steps (peak 547, amortized 379.7265625).
Publication writes 1,504 metadata rows, with peak 13 against the frozen bound of
24; cleanup writes 524 metadata rows, with peak 5 against the bound of 16.
Artifact metadata inserts and cascading deletes are included. The changes insert
32 new 64-byte payloads, reclaim 32, and return zero old payload bytes. Existing
artifacts are compared at one addressed key inside SQLite as in v2. Hashing is
local CPU work over one 64-byte input and fixed lineage fields, not a measured
native-index or disk-I/O cost.

The actual dispatch counts are 3,968 for publication and 1,532 for cleanup, or
31 and 11.96875 per change. Returned rows are 1,312 and 892 respectively. These
values are intentionally visible: the candidate demonstrates independence from
corpus size, not a finalized low-dispatch production implementation.

After all pins are released, each namespace has exactly N current membership
rows and N artifact/payload rows; the namespace holding an unknown operation
retains one additional artifact/payload and pending reference, two generation
records, and two explicit outstanding source changes. The other has one
generation and no pending reference or outstanding change. There is no orphan
artifact metadata, dirty source or retired-pin metadata. Final retirement uses
5,703 VM steps, 96 metadata writes and two payload deletions, independent of N.
Earlier pin retirement during the distinct-output custody scenario is recorded
in that separate scenario's counters. One current-generation lookup plus two
warm release calls uses seven metadata rows/dispatches, 147 VM steps and zero
payload bytes.

The v3 contract was frozen at SHA-256
`e68e3a7a3745e7f9857a91c6d783e6b0bb157f4522ab499e3a404536550d6327`.
The matrix completed in 7.927953 seconds including exact oracles on SQLite 3.50.4.
The raw report, frozen-contract coordinate and imported-source hashes are in
`/private/tmp/branespace-vector-artifact-feasibility-2026-10-30.json`.
Original append-only and v2 source files remain byte-for-byte unchanged from
their recorded hashes.

> Historical checkout note: the standalone `tests/integration/relevance/vector_feasibility` prototype harness referenced in the reproduction commands below is preserved in Git at commit `1778b7dd02a97a4777a2bdd3e2c492fc22899001`.

Executed verification:

```sh
.venv/bin/python -B -m tests.integration.relevance.vector_feasibility.artifact_screen \
  --output /private/tmp/branespace-vector-artifact-feasibility-2026-10-30.json
.venv/bin/python -B -m unittest \
  tests.integration.relevance.vector_feasibility.test_screen \
  tests.integration.relevance.vector_feasibility.test_versioned \
  tests.integration.relevance.vector_feasibility.test_artifacts
.venv/bin/ruff check tests/integration/relevance/vector_feasibility
.venv/bin/ruff format --check tests/integration/relevance/vector_feasibility
```

Eleven focused tests passed; Ruff and formatting checks passed. V3's additional
tests exercise each hashed lineage field and the full small fixture with exact
old/new artifact bytes, failed forgeries, custody and measured work. These are
R&D results only. The canonical binding oracle and already-admitted model output
are fixture preconditions, not implementations of canonical storage, source
authorization, effect receipt verification, crash-persistent pins or recovery.

The next representation gate can use v3 as a surviving candidate, after freezing
PostgreSQL and Oracle ANN quality/resource criteria separately. It must test
candidate starvation among staged/obsolete/unknown artifacts, exact pinned and
current generation membership, admission/release fences, warm query material
reuse and reclamation. Existing native/lexical support bounds are unchanged.
This screen selects no production strategy, makes no native ANN/latency claim,
and changes no production code, public API, ADR or provider repository.

## Frozen native ANN artifact gate

This next prototype is `shared_artifacts_v3_ann`, not a production strategy.
The following dataset, tolerances and resource limits are frozen before its
implementation or native query results. It isolates whether one physical ANN
collection can serve interval membership across retained generations. Each exact
owner/privacy/vector-space/facet scope has its own collection: unrelated owners
do not share an ANN graph. Two independently queried scopes deliberately reuse
source/version labels; artifact identities and membership remain scope-bound.

For scope A, current eligible cardinality N is 256 then 4,096. At each N, retained
historical artifacts M are 0, 2,048 then 32,768, in that order. Two old generation
pins protect those bytes. Up to N/2 historical rows are obsolete versions of
current sources; the remainder are deleted sources whose historical intervals
ended before the current epoch. These deletions were processed in bounded prior
batches, not an oversized pending backlog. Both pins may reference the same
artifact. There are also 64 staged, 64 unknown and 64 abandoned awaiting cleanup
artifacts, without published intervals. Staged/unknown artifacts belong to two
bounded pending operations; unknown remains unknown. Scope B has 256 live
artifacts with colliding source labels, no history overhang, and its own index.

All vectors have 16 deterministic float32 components and unit-L2 normalization.
Eight fixed query vectors lie near one unit axis. Every ineligible A artifact is
closer to every query than any eligible A artifact; eligible vectors have distinct
deterministic distances. This deliberately tests starvation rather than uniform
random filtering. A Python cosine oracle ranks only eligible exact artifacts
from the original float32 bytes. Native exact SQL may independently verify that
oracle outside performance windows; it can never satisfy the ANN gate.

Each query asks for k=20. Every measured result must contain exactly 20 unique,
eligible, same-scope artifacts, with no staged/unknown/abandoned/obsolete/deleted
leakage. Recall@20 must be at least 0.90 for every query and mean recall at least
0.95 across the eight queries, separately for each engine/case/repetition. This
permits at most two approximate misses per query and one miss on average; it is
a fixed R&D tolerance, not a new public retrieval guarantee. Distances are
compared in double precision over supplied float32 bytes; ties within 1e-7 at
the twentieth distance count as equivalent. Original returned bytes must match
their artifact identity exactly.

Use the existing admitted recipes without rescue tuning: PostgreSQL 17 and
pgvector 0.8.7, HNSW m=16/ef_construction=64/ef_search=64, strict iterative order,
max_scan_tuples=20,000, scan_mem_multiplier=1, query work_mem=4MiB and build
maintenance_work_mem=64MiB with parallel build disabled; Oracle 23.26.3+ within
major 23, IVF with eight neighbor partitions, target accuracy 95 and parallel 1.
Record actual native versions. PostgreSQL's max_scan_tuples is approximate and
excludes the initial scan, so it is not reported as an exact tuple count.
[pgvector's primary documentation](https://github.com/pgvector/pgvector#iterative-index-scans)
describes that limitation and post-index filtering. Oracle's
[IVF plan documentation](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/optimizer-plans-ivf-vector-indexes.html)
and [index hints](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/vector-index-hints.html)
define the prefilter transformation; a hint alone is not execution evidence.

Freeze these additional rejection criteria:

- The executed plan must use the intended ANN index and bounded top-k path.
  A full artifact scan and exact distance sort, including an optimizer fallback,
  is rejection even if recall is perfect. An index name in catalog metadata is
  insufficient. Record PostgreSQL EXPLAIN ANALYZE/BUFFERS and Oracle executed
  plan statistics, including rows, starts, logical reads and temporary work
  where exposed. Unavailable work counters are unverified, never zero.
- Reported vector candidate rows examined, including filter removals where
  exposed, must be at most max(4,096, 2*N) per query; logical buffer gets must be
  at most 65,536 and temporary spill bytes zero. The 4,096 floor allows roughly
  200 candidates per requested result; 2*N permits wider search at the larger
  live corpus while excluding a scan proportional to retained history. These
  are conservative prototype bounds, not an inference about hidden ANN visits.
  If the engine cannot expose enough evidence to enforce a bound, that bound
  remains unverified and the candidate cannot pass this gate.
- Native query timeout is five seconds. Build timeout is 120 seconds per index;
  each engine's experiment subprocess is capped at 300 seconds after readiness.
  No larger memory/candidate limit, exact fallback or retry follows rejection.
- PostgreSQL uses a fresh cached-image container capped at 512MiB, one CPU and
  512MiB temporary data. Oracle uses a fresh cached-image container capped at
  4GiB, two CPUs and 1GiB shared memory. No existing database, shared schema,
  image pull or persistent host volume is used. Cleanup is separately confirmed.
- For each case, run one cold nomination plus two identical warm nominations
  per query. Warm queries must not load/hash the whole corpus to validate a hit.
  Read fixed current epoch/source-revision metadata, nominate at most k IDs,
  hydrate at most k original payloads, and recheck release metadata. At most
  four ordinary dispatches and 1,280 payload bytes may return for one query;
  plan/statistics collection is separately counted instrumentation. Native
  in-server vector access remains visible through work counters.
- Cold historical membership/byte checks reproduce both pinned views. Releasing
  pins and reclaiming removes obsolete/deleted/abandoned bytes, preserves current
  plus staged/unknown custody, and cannot rewrite unknown into success. Injected
  source-revision change between nomination and release must refuse release.
  These are prototype metadata fences, not implemented permission or receipt
  semantics. Scope B must remain queryable when A is pending/unknown.

Stop an engine candidate after its first failed case and preserve the partial
report; later cases remain not run. No cross-engine pass is inferred. A surviving
result covers this bounded dataset only, not production ANN quality, lexical
support, operation recovery, schema migration or plugin conformance. No ADR or
public API decision follows unless all required gates are separately satisfied.

## Native ANN artifact outcome

The native candidate did **not** survive the frozen gate. PostgreSQL exposed a
shared-history starvation failure. Oracle failed the uncontended control's
quality threshold before its history cases were entered; that result does not
establish an Oracle history-specific failure. Neither result selects a production
replacement. The SQLite v3 result remains evidence for artifact identity and
membership mechanics, not for native ANN feasibility.

The native contract was frozen at SHA-256
`5f1d1689787dccf8e4b3b55958c922b97af5eec1fd067f1cd22e46f80c01448c`.
Each fresh fixture captured immutable prototype source, the frozen document,
launcher and their coordinates. Only cached images were used. PostgreSQL was
17.11 with pgvector 0.8.7 and psycopg 3.3.6; Oracle was 23.26.3.0.0 with
python-oracledb 26.0.1. All connection, own-container and private credential-file
cleanup was confirmed. No shared database or production source was changed.

| Engine and population | Measured queries | Result | Candidate rows | Logical buffer reads |
| --- | ---: | --- | ---: | ---: |
| PostgreSQL A: N=256, M=0, plus 192 unpublished artifacts | 24 | Recall 1.0 throughout | At most 212 | At most 1,339 |
| PostgreSQL A: N=256, M=2,048, plus 192 unpublished artifacts | 24 | Recall 1.0 throughout | At most 2,260 | At most 13,600 |
| PostgreSQL A: N=256, M=32,768, plus 192 unpublished artifacts | 1 | **Zero results; recall 0.0** | 19,808 | 119,954 |
| Oracle B: 256 live control artifacts, no unpublished/history overhang | 1 | **20 valid results; recall 0.35** | 77 | 43 |

PostgreSQL's failed executed plan was a real HNSW index scan. It removed 19,808
ineligible candidates, made 19,808 membership-index probes and exhausted its
bounded search without returning a current result. It exceeded both frozen
work limits. Raising the search allowance or scanning all history would not
satisfy this experiment's bounded-work objective. The three N=4,096 cases were
not run. Both smaller cases passed the first and two warm repetitions, cold
pinned/current byte checks, source-revision release refusal, and reclamation
that retained current/staged/unknown bytes. Their ordinary query path used four
dispatches and returned at most 1,280 original payload bytes; the independently
executed EXPLAIN query is counted separately. The failed case's cold membership
checks passed, but its later release/reclamation checks were not entered.

Oracle's executed plan used the IVF centroid and selected-partition path, then
sorted 77 candidates for top 20. Its hash join also scanned 256 base-table rows.
The first extractor incorrectly treated that lookup scan as an exact-distance
fallback. A focused regression and a separate reclassification of the preserved
plan correct that label: ANN was used, and **recall alone rejects this control**.
The original report remains intact. No native ANN retry or recipe change followed
the rejection. A separate fresh, exact-only diagnostic verified all 256 stored
native vector byte strings and all eight native exact top-20 rankings against
the Python oracle. Maximum cosine-distance disagreement was
`5.2991577237371246e-08`. This rules out the suspected encoding/distance mismatch
for the control. Exact SQL is validation only and cannot count as an ANN pass.
Oracle A starvation, warm repetitions, release and reclamation remain unrun.

Before the Oracle candidate entered any case, a setup-size query failed with
`ORA-01745` because its bind name was the reserved word `table`. That harness
failure was retained; changing it to `collection_name` allowed the original
experiment to run without changing its dataset, recipe or thresholds.

No measured query spilled temporary work. Reported container samples were at
most 201.6MiB for PostgreSQL and 2.295GiB for Oracle, within the fixed resource
caps; sparse samples are not peak-memory guarantees. Internal graph visits and
server peak-query memory remain unavailable. PostgreSQL's EXPLAIN is a separate
execution, not an instrumented capture of the preceding nomination. The first
query follows fixture construction and cold membership checks, so “first” does
not claim cold OS/database buffers. Native embedding columns and original-byte
columns coexist in this prototype; it does not measure a finalized physical
representation's write amplification.

Disposable evidence locations:

- PostgreSQL result and cleanup:
  `/private/tmp/brane-native-ann-postgresql-ovckk148/`.
- Oracle setup failure:
  `/private/tmp/brane-native-ann-oracle-rworr_4p/`.
- Oracle candidate result, cleanup and `plan-reclassification.json`:
  `/private/tmp/brane-native-ann-oracle-_m8fkbmf/`.
- Oracle exact-only measurement validation:
  `/private/tmp/brane-native-ann-oracle-323q0cpz/`.

Executed native commands (each experiment deadline 300 seconds after readiness):

```sh
.venv/bin/python -B /private/tmp/brane-native-ann-run.py postgresql
.venv/bin/python -B /private/tmp/brane-native-ann-run.py oracle
# First Oracle command failed in setup; repeated once after the bind-name fix.
.venv/bin/python -B /private/tmp/brane-native-ann-run.py oracle --validate-control
```

The checked-in prototype is `native_ann_data.py`, `native_ann_postgresql.py`,
`native_ann_oracle.py`, `native_ann_screen.py` and `test_native_ann.py` under
`tests/integration/relevance/vector_feasibility`. Six focused local checks cover
the adversarial corpus, exact oracle, rejection rules, unavailable counters,
native plan classification and exact-control byte validation. Ruff and formatting
checks pass. All seventeen local prototype checks passed together with:

```sh
.venv/bin/python -B -m unittest \
  tests.integration.relevance.vector_feasibility.test_native_ann \
  tests.integration.relevance.vector_feasibility.test_screen \
  tests.integration.relevance.vector_feasibility.test_versioned \
  tests.integration.relevance.vector_feasibility.test_artifacts
.venv/bin/ruff check tests/integration/relevance/vector_feasibility
.venv/bin/ruff format --check tests/integration/relevance/vector_feasibility
```

These are focused R&D results, not release qualification. A different
representation needs a new frozen hypothesis and gate before its experiment;
this failed shared-graph candidate is not retuned into acceptance.

## Architectural continuation after the native failures

This is design research, not a frozen next experiment, accepted architecture or
implementation authorization. The next candidate should separate **artifact
custody** from **the current searchable population**. Keep v3's immutable exact
artifacts and generation membership for pins, receipts and recovery, but do not
put every retained artifact into the serving ANN graph. The smallest credible
next hypothesis uses two reusable serving slots per exact compatible scope:
one promoted and one private standby. It needs new evidence, particularly for
native deletion/cleanup cost and Oracle quality; it is not a demonstrated fix.

Let N be current live vectors, delta the actual changed vector identities, P=2
historical custody pins, U=2 unfinished-generation custody slots, B the admitted
operation batch bound, F physical query fan-out, and D physically retained but ineligible
entries in the searched native index. B must count both existing host bounds:
64 source items and 256 tombstones; the public vector page remains at most 32.
Those are distinct bounds, not interchangeable definitions of a batch.

| Candidate | Ordinary work and query | Principal unresolved cost or correctness condition |
| --- | --- | --- |
| One mutable current index + immutable artifact history | One new artifact and one serving-vector placement per changed vector; F=1; history stays outside ANN | Mutating it during provider finalization changes the still-Core-promoted view. Requires an explicit atomic activation/promotion contract, or introduces a query-availability gap. Do not hide that change inside `seed_vectors`. |
| Two reusable serving slots + immutable artifact history | One new artifact and at most two serving-vector placements per changed vector across both slots; F=1; constant-size generation/slot manifest | Old callback readers must settle before slot reuse. Native dead entries and periodic maintenance require their own bounds. Extra physical serving storage is explicit, approximately two live copies plus native index structures. **Preferred next hypothesis.** |
| Immutable base + bounded leveled deltas | Delta insertion; F<=4; size-triggered merges rather than every fourth publication | Each level adds copying; excluded entries need an absolute bound, not a percentage. Full-base cleanup can dominate the amortized cost. A fixed small delta buffer cannot deliver corpus-independent compaction under adversarial replacements. Retain as comparator, not a presumed solution. |

The two-slot protocol preserves the current separation between provider completion
and Core promotion. A private standby first catches up to the exact promoted base
using retained, completed deltas, then applies the successor's admitted deltas.
Its sealed generation/recipe/membership facts become ready before Core promotes
that exact generation. Core remains the only promotion owner. Queries resolve the
Core-promoted generation to a matching sealed slot revision, not a mutable slot
name alone. A stale generation cannot alias later contents of a reused slot.
The previous slot becomes reusable only after its short callback readers settle.
The next successor must not overtake catch-up or acquire a third serving slot.

Durable historical pins retain immutable membership and exact artifact bytes;
they do not indefinitely pin an obsolete native graph. This preserves the
experiment's cold historical custody requirement and the current API's
current-promoted-generation query boundary. It does not introduce historical ANN
queries. If a real consumer requires ANN over a durable old pin, this two-slot
proposal is insufficient and that requirement must be surfaced before selection.
An unknown standby operation preserves its exact artifacts, operation and slot
custody and stops successor work in that scope; it cannot mutate the promoted
slot or release quarantine by slot reuse. Two unfinished-generation records do
not mean two concurrent standby writers. The two physical slot custody records
are an additional fixed metadata cost, not extra query-visible generations.
Source CRUD remains independent of maintenance.

Catch-up is charged to real changes since that slot's last sealed state. It
cannot scan/hash N vectors to discover a one-item delta, traverse an unbounded
generation chain, or re-embed already completed output. Keeping slots at most one
completed generation apart bounds the necessary delta journal; a generation may
still span several bounded batches. Initial construction and incompatible target
changes are explicit full builds. Retention never infers a committed effect from
the existence of a native object, and ordinary native DML acknowledgement loss
retains the existing exact-operation recovery rules.

The derived ordinary payload-placement budget is `delta + 2*delta = 3*delta`,
excluding initial creation. This counts immutable artifacts and both serving
row copies, not native graph internals, WAL/redo, reads or maintenance. Those
must be measured separately and included in total cost; the formula is not a
claim that native insertion is constant time. If both native indexes require
full rebuilding every T changed vectors, their additional amortized vector
processing is approximately `2*N/T`. For example, rebuilding each after N
changes already adds two full-vector visits per change. It cannot be called a
pass of the original four-placement screen by hiding rebuilding in a background
window. A new component budget must be justified before the next experiment.

Removing retained history from SQL membership filtering does not automatically
remove native ghosts. pgvector 0.8.7 documents reduced result counts from dead
tuples and potentially expensive HNSW vacuuming; its recommended reindex step
itself has material cost. Oracle documents IVF efficiency/accuracy degradation
after significant DML and manual or automatic reorganization. These are separate
engine obligations: prove transactional deletion visibility, bound physical dead
work and oldest active snapshots, account for automatic maintenance, and measure
cleanup/rebuild peak and amortized costs. A query cannot trigger cleanup, expand
its search until successful, or claim ready coverage when the budget is exhausted.
See [pgvector 0.8.7](https://github.com/pgvector/pgvector/blob/v0.8.7/README.md#vacuuming)
and [Oracle IVF reorganization](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/rebuild-ivf-index-online.html).

For the immutable comparator, if a corpus-sized base is rewritten every T
changes, base copying alone costs `N/T` per change. Even ignoring intermediate
merges, keeping original insertion plus copying within four placements requires
`T >= N/3`. A four-run arrangement whose bounded buffers force cleanup every 256
changes already costs at least 16 old-vector copies per change at N=4,096.
Increasing the interval retains more obsolete candidates. If a searched segment
contains at most D excluded entries, an exact ordered search needs up to `k+D`
nominations to guarantee k eligible results; a fractional deletion bound does
not provide that guarantee. A fixed per-segment top-k merge has a conservative
allowance of `F*k + sum(D_i)`, before approximation error. A bounded oversampling
rule still needs native recall/work evidence, distinguishing internally examined
candidates from the at-most-2,048 references exposed at the public boundary;
it cannot be substituted into the failed experiment. With
fixed F and a fixed small D, arbitrary-N immutable whole-base compaction cannot
have a corpus-independent amortized bound. A finite supported envelope or a
different maintenance mechanism must be explicit.

Two pins bound the number of views, not their bytes. Artifact custody is the
union of current, both pinned memberships, the lagging standby and unfinished
generation artifacts. A conservative bound is
`N + N_pin1 + N_pin2 + N_standby + sum(C_pending)` before deduplication, where
each C is an explicit whole-generation retained-artifact bound. `U*B` is not a
valid substitute: an unfinished generation may have completed many batches
before its current operation becomes unknown. The standby also keeps superseded
artifacts until catch-up removes its references. An old 32,768-item pin remains
that large after current membership shrinks to 256. Quotas/admission must account
for actual retained bytes and native structures without evicting accepted pins
or unknown outcomes. After pin retirement, standby catch-up and abandonment,
the artifact store can return to current plus exact unresolved custody; this
does not eliminate the two serving copies. The storage tradeoff is explicit.

The next research gates should be ordered as follows, before production design:

1. Prove the two-slot state/custody model with exact source changes, bounded
   delta catch-up, competing publication, reader drain, source/grant drift,
   crash/unknown custody and large historical pins. Reject any per-small-update
   N-sized acquisition, third slot, aliasing, or change to still-promoted data.
2. Independently validate each native recipe on current-only control data,
   including replacements/deletions and adversarial distributions. Oracle's
   failed fixed recipe is not repaired by changing representation. A different
   provider shortlist/recipe is a separately frozen quality experiment and,
   where semantics change, a different admitted descriptor; no silent exact
   fallback or lowered recall threshold is permitted.
3. For a surviving recipe, derive and freeze native dead-work and maintenance
   budgets, then test long churn with both slots, pinned history and bounded
   readers. Count physical work across foreground and background operations.
   Repeat current-query quality before, during and after cleanup. If this cannot
   satisfy the fixed work/quality envelope, reject the native candidate instead
   of treating two logical current tables as proof.
4. Compare the bounded leveled alternative only with an explicit capacity,
   merge schedule, absolute exclusion bound, total physical-copy budget and
   sealed cross-segment ranking semantics. No candidate currently proves all
   existing query/quality/pin requirements together; the two-slot candidate
   removes the demonstrated historical-filter cause with fewer new mechanisms.

## Frozen two-slot v4 custody and placement screen

This new R&D gate is fixed before implementation or measurement. It does not
replace any earlier gate, retry the failed Oracle recipe, implement the public
seed API, or authorize the proposed ADR amendments. It tests the preferred
two-slot hypothesis with exact SQLite rows; native ANN quality, index ghosts,
reorganization, WAL/redo and native lock semantics remain separate gates.

The candidate retains immutable v3 artifact identities and exact historical
membership. Exactly two physical serving slots exist per exact synthetic
owner/privacy scope. Each slot has a monotonic seal and generation identity;
the promoted head selects one seal. A private successor catches the other slot
up from the preceding completed delta journal, then applies its own admitted
deltas. Publishing changes the logical head without overwriting the former
promoted slot. A known abandoned successor restores only its changed identities;
that reverse work is measured. Unknown state retains its slot and artifacts and
fences subsequent maintenance. No query initiates maintenance or selects a third
slot. No production source or feature-plugin contract is changed.

Use fresh SQLite/WAL files, synthetic 16-component float32 artifacts, corpus
sizes 256, 1,024 and 4,096, and two unrelated scopes. Run 64 publications per
scope with the previous replacement/restore/tombstone/restore sequence. Hold
the initial and generation-32 memberships as historical custody pins. Ordinary
payload placement, catch-up, cleanup, source writes and exact verification are
separate windows; every maintenance window contributes to total work.

The prototype's finite generation envelope is at most 1,024 distinct changed
identities and 4 MiB of new artifact bytes. Each application/catch-up callback
places at most 32 payloads or processes at most 256 tombstones. These are
research admission bounds, not proposed product limits. A multi-batch pending
generation must retain its full accumulated bytes; two unfinished slots never
justify accounting only `2 * callback_batch`. Capacity is checked before writes.

Readers use an actual cross-process shared guard before opening their snapshot
and verifying current generation/seal. Reuse requires the corresponding
exclusive guard with a nonblocking refusal. This local file guard is a SQLite
test surrogate, not evidence that current PostgreSQL or Oracle guards implement
the same protocol. Deterministic process barriers, not timing sleeps, will test
a callback crossing promotion, blocked reuse, independent source mutation,
retired-controller rejection and resumed reuse after confirmed reader exit.
No query guard or native read transaction spans a provider/model effect.

Rejection criteria are fixed:

1. Exact current and cold pinned memberships/bytes must match the independent
   oracle through both slots' reuse. A stale seal, foreign scope, source/grant
   drift, competing successor or uncertain outcome must not return eligible
   current results. The current slot cannot change during private preparation.
2. Across ordinary changes and final catch-up, each new immutable output causes
   at most one artifact insertion and two serving placements. Deletions are
   counted separately, including both physical slots. Abandonment, initial
   build and deliberate full rebuild costs remain visible separate totals.
3. An ordinary single-identity change must not fetch existing payloads into
   Python or scan the live corpus to discover its delta. SQL-internal payload
   copies count as placements and bytes. Per callback, mutation work is bounded
   by its supplied page plus fixed slot/head metadata; corpus-dependent VM
   growth beyond index lookup costs rejects the algorithm and is investigated.
4. Busy standby refuses without payload or slot mutation. Source CRUD still
   commits; no third serving object, reader eviction or timeout-based release
   is permitted. A source advance may make current queries indexing-pending.
5. Pin retirement and artifact cleanup are resumable bounded pages. A large old
   pin after corpus shrink remains charged at its actual bytes. Cleanup must
   preserve current, standby, accepted pins and all pending/unknown artifacts.
6. Report actual slot rows, immutable bytes, retained membership/operation rows,
   callback count, SQL dispatches, VM work, cleanup backlog and application
   payload traffic. Reopening the prototype must preserve its durable slot,
   pending and pin custody. Unavailable native ANN/dead-entry costs are explicit
   unknowns, never counted as zero or inferred from exact SQLite results.

Before any native follow-up, a separate fixed gate must choose a surviving
current-only recipe and specify the maximum churn/retention envelope, cleanup
trigger, peak work, amortized rebuild cost and reader backpressure. Oracle's
failed IVF-8/target-95 control remains failed. Even a complete v4 pass can only
support the representation/guard protocol; it cannot select a production native
recipe or establish bounded native maintenance.

Any surviving choice needs a bounded amendment to Accepted ADR-161/175 before
production changes. ADR-161 owns exact generations, provider completion, Core
promotion and uncertainty; ADR-175 owns selected persistence, stable native
object custody and operator-only DDL. Stable reusable slots differ from today's
Job/generation-specific native tables and FKs. The public `ProjectionStateTransaction`
`seed_vectors` explicitly copies at most 32 vectors and returns a copy cursor;
`inherited_state_materialized` currently proves that copied base. New bounded
base inheritance/manifests need explicit contract semantics, receipt validation,
query binding and compatibility admission. Preserve v1 semantics or apply the
owner-approved pre-release API correction with exact digest rejection; do not
silently return a completed zero-copy seed to old consumers.

The logical artifact/generation operations must work through the selected storage
contract for all five adapters. Native capability facts remain content-free and
optional: PostgreSQL and Oracle need separate physical evidence; SQLite, MySQL
and SQL Server retain their admitted bounded strategies. The current 4,096-item
native lexical envelope does not expand. The provider owns ranking, model and
representation policy; adapters own SQL, physical objects and native maintenance;
Core owns its existing host-local coordination only. No raw handles, provider
identity branches, extra per-helper pools, feature-plugin DDL or cross-plugin
tables follow. Independent authority-local apps retain their own work/generation
ownership and are not converted to Core Jobs. Public-only plugin/provider
fixtures and all-five-adapter contract tests remain selection requirements.

## Two-slot v4 measured outcome and remaining decision

The exact SQLite representation/custody screen passed its frozen gate on
2026-10-30. This supports the two-slot hypothesis for further native research;
it does not select a production strategy. The preceding gate body (excluding
its heading/newline) retains SHA-256
`a4a9315e04e0d36a78ea4bdfb864fc52f02e88902bd3cb686b51247cf10013a3`.

Command: `.venv/bin/python -B -m tests.integration.relevance.vector_feasibility.artifact_screen --two-slots --output /private/tmp/brane-vector-two-slot-v4-record.json`.
The artifact includes source hashes verified unchanged before/after, SQLite
3.50.4, all measured windows and explicitly unavailable metrics. It completed
in approximately 12 seconds. Initial construction and exact full-corpus query
oracles are reported separately from ordinary maintenance.

| Measured work, two scopes / 128 publications | N=256 | N=1,024 | N=4,096 |
| --- | ---: | ---: | ---: |
| Artifact + serving placements, including final catch-up | 224 | 224 | 224 |
| Serving deletes | 64 | 64 | 64 |
| Maintenance callbacks / SQL dispatches | 642 / 8,854 | 642 / 8,854 | 642 / 8,854 |
| Maintenance VM instructions | 256,670 | 256,670 | 256,670 |
| Cleanup callbacks / SQL dispatches | 130 / 3,212 | 130 / 3,212 | 130 / 3,212 |
| Cleanup VM instructions | 90,152 | 90,152 | 90,152 |
| Existing payload bytes fetched by maintenance | 0 | 0 | 0 |

The 224 placements comprise 32 newly admitted immutable artifacts plus 192
serving placements for 96 non-tombstone outputs. Reusing the already retained
A artifacts saves 64 artifact insertions; this is not evidence of fewer than
three placements for an entirely new output. Initial construction costs three
payload placements per live member. No SQL-internal copy is omitted. Source
mutations, pin admissions/releases, metadata writes and exact query-oracle
payload traffic are separate reported windows; the many private-prototype SQL
dispatches are measured overhead, not a production SQL-budget qualification.

Focused regression command: `.venv/bin/python -B -m unittest tests.integration.relevance.vector_feasibility.test_artifacts -q`.
Ten tests passed in approximately one second; scoped Ruff and whitespace checks
passed. A real spawned reader holds its old coherent snapshot across promotion;
reuse refuses before slot/payload writes while independent source CRUD commits.
After confirmed reader exit, reuse succeeds and the old release/controller fails.
An injected rollback failure preserves the primary exception and retains the
guard until native close confirms settlement. Two distinct historical output
pins survive repeated reuse of both slots and reopening the store.

The separate custody measurement retained all 96 unknown outputs from three
32-output callbacks: 6,144 bytes, not a two-batch estimate. A pinned 256-member
view still retained 16,384 immutable bytes after the live corpus shrank to 32.
Its release wrote one metadata row; eight cleanup callbacks subsequently removed
224 artifacts, at most 32 per callback. A known abandoned 96-output successor
required three reverse callbacks, 96 serving rewrites and then three cleanup
callbacks deleting its 96 unused artifacts. These costs are included separately.

The prototype admits only one private successor. It also refuses new admission
until prior artifact cleanup settles. Together with two durable pin slots this
bounds interval versions per dirty source; omitting that backpressure permits
unbounded per-source cleanup after repeated updates. The generation guard is
conservatively stricter than the frozen distinct-identity envelope: it allows
at most 1,024 source-change records, even if several name the same identity.
The 4 MiB byte guard is present, but these 64-byte artifacts and 1,024 changes
exercise at most 64 KiB. Larger native vector widths, sustained update rates,
real callback deadlines and the eventual production generation envelope remain
unproved. The prototype's bounded change-journal scans can grow with that
explicit generation envelope; constant live-corpus VM work does not imply
constant work as a batch is enlarged.

Two slots do not bound native dead index entries or rebuild work. For new
outputs the logical placement floor is three; rebuilding both N-member serving
copies every T changes adds at least `2N/T` placements per change, before index,
WAL/redo, cleanup and synchronization costs. A four-placement ceiling therefore
requires `T >= 2N` even under that optimistic accounting. Rebuilding every N
changes costs at least five. Neither interval has been qualified. PostgreSQL
and Oracle need a separately frozen churn/recall/cleanup gate and whole-callback
native guards. Oracle's failed IVF control stays failed; no retuning or native
rerun was performed here. A long reader or unresolved slot can defer indexing
indefinitely; a timeout cannot authorize reuse, and source writes remain free to
make retrieval explicitly indexing-pending. These are the decisions and native
obligations to settle before proposing Accepted ADR/contract amendments.

## Frozen PostgreSQL two-slot native churn gate v5

This separate R&D candidate asks whether the unchanged PostgreSQL HNSW recipe
can keep current-only query quality and bounded work until the earliest full
rebuild interval compatible with the four-placement screen. It does not retry
Oracle's failed uncontended IVF recipe, accept the proposed ADR amendments or
implement a production storage contract. The older experiments remain unchanged.

Run N=256 first, then N=4,096 only if the smaller case survives every check.
Use the existing 16-component float32 deterministic inputs, eight fixed queries,
cosine oracle/tie tolerance, PostgreSQL 17/pgvector 0.8.7 and unchanged HNSW
m=16/ef_construction=64/ef_search=64/strict-order/max_scan_tuples=20,000,
scan_mem_multiplier=1, work_mem=4MiB, maintenance_work_mem=64MiB and no parallel
index build. Each case has exactly two N-member current serving tables/indexes.
An independent immutable artifact table retains 32,768 historical and 192
unpublished artifacts outside both ANN graphs. Its exact old bytes are checked
cold; no query scans or hashes it. No historical-query permission is inferred.

Initial construction is a separate comparable bulk-build control. Then process
exactly T=2*N new outputs in fixed pages of 32 source identities: one full pass
replaces each source with a farther version; a second pass tombstones each page,
then restores it with another farther version. The slot opposite the promoted
head catches up only the preceding completed page, applies the next page, seals,
and promotes. Final catch-up leaves both slots current. Every new output has one
immutable-artifact insertion and two serving placements; tombstone deletes are
separately counted. There is no corpus scan to discover changes, third slot,
query-triggered maintenance or retry with changed settings.

Quality windows occur at the initial control, N/2 new outputs, N outputs, the
first 32-source tombstone publication, and 2*N outputs before and after scheduled
maintenance. Each window runs all eight queries once and repeats twice. Every
result must retain the earlier gate's 20 unique eligible identities, exact bytes,
recall >=0.90 individually and mean >=0.95 per repetition, actual HNSW index scan,
observed candidate rows <=max(4,096,2*current_live), logical reads <=65,536, zero
reported temporary spill and five-second query timeout. Data acquisition remains
four ordinary dispatches and <=1,280 returned payload bytes. Actual session-guard
and transaction lifecycle dispatches are counted separately and in the total;
they are not hidden or claimed to fit the older four-data-dispatch counter.

Before a coherent query snapshot, acquire a session-level shared exact-slot
advisory lock; retain it until rollback/cleanup settles. Reuse takes a nonblocking
exclusive exact-slot lock before its write transaction. A separate deterministic
native two-connection barrier checks that a reader spanning promotion blocks
reuse, an independent source revision can advance, and confirmed reader exit
allows reuse while the old seal is refused. These extra control statements and
any snapshot/guard failure are explicit. This is a native protocol screen, not
proof of production callback integration or uncertain-operation recovery.

Table autovacuum is disabled for this fixture so foreground churn is not silently
rescued by unmeasured cleanup. Only after T=2*N and successful pre-cleanup quality,
reindex both serving indexes and vacuum both serving tables. Both rebuilds are
charged 2*N live-vector visits in addition to 3*T ordinary payload placements:
`(3*T+2*N)/T=4`. This accounting is a logical floor, not an upper bound on internal
graph operations, WAL or I/O. No cleanup follows an earlier rejected query.
Index build and scheduled maintenance retain 120-second per-index deadlines;
the entire ready fixture retains a 300-second subprocess deadline, 512MiB RAM,
one CPU and 512MiB temporary data. Only a cached image and disposable loopback
credentials/container are used; cleanup is verified independently.

Native work includes initial build, all DML/catch-up, fixed query windows and
scheduled cleanup as separate windows and whole-cycle totals. The preloaded
bundled `pg_stat_statements` observer captures utility/DML time, calls, rows,
shared/local/temp block work and WAL. `pgstattuple` supplies exact heap live/dead
counts outside measured windows; relation/index sizes and WAL-LSN deltas provide
additional physical evidence. Missing observer support fails measurement rather
than inventing zero counters. Statistics are content-free aggregates; SQL text,
parameters and payloads are not persisted. Internal HNSW distance evaluations,
index-ghost counts and peak per-query server memory remain explicitly unavailable.
These are instrumentation extensions in an isolated fixture, not dependencies or
configuration changes to production.

Compare whole-cycle WAL, logical block work, elapsed time and retained bytes per
new output at both N, alongside each size's fresh bulk-build cost per vector.
Do not invent an absolute maintenance-I/O threshold without a measured control.
Unexplained superlinear per-output growth or query work driven by retained
history rejects feasibility; HNSW construction/search growth is reported against
the same recipe's control rather than relabeled constant work. A successful
logical-placement check alone cannot select the representation. Whole-cycle
latency/I/O and the remaining Oracle/native/public-contract obligations must be
resolved before any production decision. Stop after the first failed case,
preserve partial evidence, and leave later windows not run.

## PostgreSQL two-slot native churn v5 outcome

Both stages survived the frozen query-quality, placement and resource checks.
This is bounded feasibility evidence for the PostgreSQL current-only candidate;
it does not select production storage or repair Oracle's separate failed recipe.
The source-matched run used PostgreSQL 17.11, pgvector 0.8.7 and psycopg 3.3.6 and
took 48.215 seconds, including exact Python oracles and reporting. The sampled
container peak was 450 MiB within its 512 MiB cap. Source hashes, child completion,
physical connection close, container removal and credential removal all passed.

| Observation | N=256 | N=4,096 |
| --- | ---: | ---: |
| New immutable outputs | 512 | 8,192 |
| ANN queries, across all six windows | 144 | 144 |
| Minimum individual recall@20 | 1.0 | 0.90 |
| Minimum eight-query mean recall | 1.0 | 0.95625 |
| Maximum observed nomination logical reads | 1,374 | 16,555 |
| Maximum query elapsed, excluding EXPLAIN | 0.0955 s | 0.1008 s |
| Serving placements, including final catch-up | 1,024 | 16,384 |
| Charged rebuild live-vector visits | 512 | 8,192 |
| Logical artifact + serving + rebuild placements/output | 4.0 | 4.0 |
| Whole-cycle ordinary shared buffer hits/output | 3,271.72 | 4,408.84 |
| Whole-cycle ordinary WAL bytes/output | 4,112.86 | 4,319.56 |
| Both-index reindex + both-table vacuum elapsed | 0.0297 s | 0.6394 s |

Every result contained 20 distinct current identities with exact original bytes;
every executed nomination used HNSW, and reported temporary spill was zero.
The query ledger is four data dispatches, four native guard/transaction dispatches
and one separately identified EXPLAIN dispatch. Utility/DML counters from
`pg_stat_statements` distinguish EXPLAIN work from ordinary work; its `calls`
field is the extension's observed calls, not a replacement for the explicit
transaction/driver-dispatch ledger. Window wall times include harness oracle and
reporting overhead; native execution time and per-query elapsed are also retained.
WAL-LSN deltas separately include observer/background effects and differ from the
per-statement WAL totals; neither is relabeled physical disk I/O.

The fixed cleanup was necessary physical work. At N=4,096, each HNSW index grew
from 1,523,712 bytes to approximately 4.54 million bytes before reindexing, then returned to
1,523,712 bytes. The two heaps had 2,589 and 2,649 dead rows before vacuum and zero
afterward, but each heap retained its 2,867,200-byte allocation. At N=256, indexes
grew from 106,496 to 294,912 bytes and returned to their initial size. The immutable
artifact table remained separate, retaining all experimental output versions and
the declared historical/unpublished inputs; this gate does not qualify native
artifact reclamation or arbitrary historical-pin lifetimes.

For 16 times as many live vectors and new outputs, native WAL/output increased
5.0% and buffer hits/output increased 34.8%. Ordinary DML/catch-up alone increased
from 3,062.69 to 4,276.46 buffer hits/output. Native insertion/search work is
therefore not constant merely because payload placement is constant.
Publication-only work rose from 2,962.31 to 4,268.06 buffer hits/output (44.1%)
and 3,497.56 to 3,917.26 WAL bytes/output (12.0%); the whole-cycle ratio includes
fixed query and catch-up overhead that falls per output at the larger size.
Internal graph visits are unavailable, so attributing that growth to the graph
algorithm would be an inference rather than an observed cause. Fresh
bulk-build controls were cheaper per vector than incremental graph DML and do
not justify substituting bulk cost for the measured cycle. These two finite
sizes do not establish an asymptotic bound or a production throughput envelope;
longer churn, broader vector widths/distributions and native maintenance policy
still require explicit decisions and budgets. No threshold was raised and no
failed query was retried or rescued by early maintenance.

The independent native-backend guard barrier passed: a coherent reader spanning
promotion prevented exclusive reuse; an independent source revision committed;
confirmed reader exit allowed reuse. The former slot was then resealed with
coherent current generation/source metadata; a request differing only in its
old seal was rejected before nomination. Focused synthetic regression also proves
that failed snapshot rollback retains the shared guard until native close and
preserves the primary failure. This does not establish production callback or
unknown-effect recovery conformance.

The immutable evidence is `/private/tmp/brane-native-slots-v5-postgresql-j4ng1meb/`;
`native-result.json` contains all windows and `fixture-result.json` records
`receipt_valid=true`. The frozen v5 contract SHA-256 is
`b9ee7de0845f3bd33374e35b61dce7b59fc31b2c2282d606272be64b4835635a`.
The captured launcher ran via
`.venv/bin/python -B /private/tmp/brane-native-slots-v5-run.py`.
Nine focused `tests.integration.relevance.vector_feasibility.test_native_ann`
tests, scoped Ruff and diff checks passed. No production implementation, public
API change, Accepted ADR amendment or release qualification was performed.
