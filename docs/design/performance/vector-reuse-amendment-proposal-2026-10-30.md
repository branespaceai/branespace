# Vector reuse: approved direction and implementation plan

Updated: 2026-10-31. R&D implementation and evidence, not release qualification.
The owner approved bounded logical inheritance and serving reuse, with direct
correction of the existing unreleased v1 contract. The accepted decisions live
in [ADR-161](../../adr/decisions/relevance/ADR-161-durable-relevance-projection-maintenance-authority-boundary.md)
and [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md).
This document is non-authoritative implementation detail and research history.

## Approved scope and explicit correction

Replace physical full-base seed copying with exact immutable logical inheritance,
and reuse at most two serving slots under generation and callback custody.
Update the existing v1 API and its actual provider together. Do not build a v2
protocol, version negotiation, backward-compatibility layer or legacy cutover.
Use fresh disposable databases for implementation and proof. Resetting a live
user home is a separate action and is not part of this work.

The owner's latest direction also supersedes the v6 internal-cost prerequisite:
trust native VECTOR/ANN engines and do not spend effort measuring their internals
unless those metrics are easily available. Optional journal, checkpoint or graph
counters are not pass prerequisites. Verify native search results, current updates,
slot isolation, custody and ordinary end-to-end behavior. Focus cost work on
Branespace's redundant SQL/fact acquisition, connections, full-corpus copies and
application-triggered rebuilds. The native recipe and quality thresholds remain
unchanged in the completed bounded Oracle check.

## Evidence and its limits

| Evidence | Established result | Limit |
| --- | --- | --- |
| [Logical two-slot v4](/private/tmp/brane-vector-two-slot-v4-record.json) | Exact immutable bytes and historical membership survived reuse; bounded placement, cleanup, stalled-reader and uncertainty cases passed | SQLite research representation and surrogate guards, not production native integration |
| [PostgreSQL v5](/private/tmp/brane-native-slots-v5-postgresql-j4ng1meb/native-result.json) | N=256/4,096 current-only HNSW quality, churn, historical separation and custody checks passed; individual recall minimum 1.00/.90, per-repetition mean at least .95 | Publication-only logical hits per output rose 44.1%, WAL 12.0% at 16x N; not constant work or an all-scale proof |
| [Existing Oracle IVF control](/private/tmp/brane-native-ann-oracle-_m8fkbmf/native-result.json) and [query diagnosis](/private/tmp/brane-oracle-ivf-diagnosis-i0tgta7j/native-result.json) | Existing fixed IVF8/95 failed quality: original recall .35; direct and joined control queries both .65–.70 on the second fresh build | Removing the membership join does not repair it; this does not show every IVF recipe fails |
| [Oracle HNSW v6](/private/tmp/brane-oracle-slots-v6-ocv9_4iz/native-result.json) | Fixed 128 MiB startup admission and two 256-vector graphs succeeded; source and cleanup receipt valid | `unverified_work`: required commit-journal metadata unavailable; stopped before quality, churn or N=4,096 |

| [Oracle HNSW v7](/private/tmp/brane-oracle-slots-v7-zdm0v5k1/native-result.json) | N=256/4,096 passed initial and 32-source replacement, tombstone and restore quality; all 336 queries had recall 1.0, exact eligible payloads and pre-promotion isolation | Disposable recipe/update proof, not production adapter integration, cross-process guard proof or an all-scale claim |

These are disposable R&D artifacts, not release evidence. A valid source/cleanup
receipt does not turn an incomplete candidate into a pass. Oracle native vector
and ANN support is established by successful native index creation; v6's missing
metadata stopped our observer before quality testing and did not establish an
Oracle capability failure. Its internal-observation gate is superseded by the
explicit direction above. Preserve those earlier artifacts without presenting
their stop as a failed native quality result.

## Direct v1 implementation

In `branespace.plugin_api.contracts.relevance.projection_storage_v1`, replace
`seed_vectors` and `ProjectionSeedPage` with the bounded operation below. The
shared inert receipt belongs to the existing kernel projection port and is
exported through the public API, like the current projection values.

```python
@dataclass(frozen=True, slots=True)
class ProjectionBaseInheritance:
    target_job_id: str
    operation_id: str
    operation_digest: str
    base_generation_digest: str
    inherited_count: int

class ProjectionStateTransaction(Protocol):
    def inherit_base(self) -> ProjectionBaseInheritance: ...
```

The shared receipt, public v1 replacement and controller checks are implemented;
concrete artifact/membership adapters and integrated provider proof remain in progress.
The caller cannot select another base, namespace or physical object. Only the
exact host-opened SEED operation may inherit its captured compatible completed
base. One bounded transaction establishes exact immutable logical membership and
returns the exact content-free receipt without reading or copying the base payload
corpus. Observing a retained receipt cannot authorize replay of an uncertain effect.
All five adapters implement the same logical operation; native ANN eligibility
remains an independent adapter capability.

The Local Vector provider's SEED branch replaces its page-copy loop with one
`inherit_base()` receipt validation and authors its normal completion receipt.
Replace `inherited_state_materialized` with explicit logical inheritance completion;
serving readiness remains separate. Update the kernel value, adapter persistence,
public contract, actual provider and focused fixtures together. No worker protocol
negotiation, legacy decoding, compatibility shim or per-provider fallback is added.
Existing operation scope, grants, source facts, provider ownership and uncertain
outcomes retain their guards.

## Smallest implementation sequence

1. Apply the bounded ADR-161/175 amendment, register metadata and structural checks.
   Preserve the already accepted selected-owner lifecycle amendment.
2. Establish the shared typed v1 inheritance receipt and exact controller guards,
   then one real SQLite vertical through the actual provider: inherit a completed
   base, change one source, promote, query, tombstone and recover an uncertain
   operation. Prove old vector bytes never traverse Python during inheritance.
3. Implement the same immutable-artifact/membership lifecycle in all five
   selected adapters, with the existing generic application and public plugin
   contracts. Exact-only adapters need no duplicate serving objects; PostgreSQL
   and Oracle keep at most two native ANN serving slots. Keep exact source/provider/facet/privacy/tenant/vector semantics in
   the scope key. No helper creates another selected owner.
4. Put cross-process shared custody before the coherent query snapshot; retain it
   through the entire callback and native cleanup. Reuse needs exclusive custody.
   A stale seal, unfinished reader or failed cleanup cannot be bypassed with another
   slot. Preserve historical artifact membership independently of serving reuse.
5. Verify native PostgreSQL and Oracle search/update behavior using the approved
   native engines and ordinary bounded measurements. Internal index mechanics are
   the engine's responsibility. Separately prove Branespace does not copy the whole
   base or issue full index rebuilds for each bounded update.
6. Run the smallest disposable integrated indexing/query/recovery scenarios with
   the real external provider and all five adapters. Check warm repeated operations,
   unrelated-plugin activity, shutdown, restoration and zero active DB leases at
   external effects. Report remaining gates explicitly; no release qualification
   follows automatically from R&D success.

## Existing query semantics, traced to consumers

The inspected host-local query contract does not admit a durable historical
generation pin that can initiate another ANN query after promotion advances.
A retained generation value identifies earlier evidence; it does not authorize
historical query access. This conclusion applies to Core's host-local projection
surface. Independent authority-local applications may have their own historical
query features; this proposal neither removes nor reimplements those features.

| Boundary | Implemented evidence | Consequence for reuse |
| --- | --- | --- |
| Host query preparation | `query/local_execution.py:111`, `resolve_host_local_query_projection`, reads the current promoted record and rejects missing, lagging or quarantined state | A fresh request cannot choose an arbitrary old Job/generation |
| Public projection storage | `projection_storage_v1.py:139` declares captured generation facts; `with_snapshot` supplies a callback view rather than a generation selector | Retaining the dataclass or storage object does not grant later historical access |
| Every storage callback | `persistence/provider_query.py:128`, `_current`, requires the captured record to equal `get_promoted_for_route`; `with_snapshot:168` checks coherent state and revokes the view on exit | A later callback over an old captured generation fails after promotion |
| Invocation lifetime | `runtime/context.py:314` revokes the controller; controller checks owner thread, active state and deadline at `provider_query.py:102` | A provider cannot extend the read lifetime by keeping the Python object |
| Final release | `query/preparation.py:788` and `:825` freshly revalidate the lane/promoted record and response | A callback may finish on its coherent old snapshot, but that does not authorize release after promotion drift |
| Regression | `tests/integration/relevance/runtime/test_selected_retrieval.py:234`, `test_fresh_promotion_rejects_retained_generation_and_new_query_uses_replacement` | Existing expectations explicitly reject the retained old lane and accept a new query on the replacement |
| Native lower port | `kernel/ports/relevance/message_vectors.py:99`, `MessageVectorSearch`, says its exact promoted snapshot is not authority to query it | The internal generation argument is not a public historical-query escape hatch |

Source paths in that table are relative to `branespace/app/services/relevance/`
unless prefixed by `kernel/`, `tests/` or the public contract basename. The latter
is `branespace/plugin_api/contracts/relevance/projection_storage_v1.py`.

The legacy v2 pagination paths do not require retaining native generations:

- `spatial_neighborhoods/queries_v2.py:446` closes its provider snapshot in the
  first-query `finally`; continuation at `:455` validates current watermarks and
  provider facts, then `:657` pages stored public result values.
- `record_neighborhoods/queries_v2.py:479` likewise closes its provider snapshot;
  continuation at `:488` rereads current record facts and pages retained values.
- `spatial_neighborhoods/pagination.py:67` retains bounded public results without
  vectors or provider-private state; `:194` rejects changed watermarks/provider
  coordinates. These are process-local presentation snapshots.
- Accepted ADR-155's provider pin is operation-scoped, memory-only and closed
  after ranking. Its page cursor is not an index-generation pin. ADR-156's later
  indexed-retrieval amendment does not grant historical query access.

The durable `pin()` implementations found in `tests/integration/relevance/`
belong to the private representation experiments. Their cold exact membership
and byte-retention results describe that experiment; they do not introduce a
production durable-pin service or public historical ANN API. Core maintenance also
reads an exact completed base for seeding/recovery. That custody must survive
physical serving-slot reuse through immutable artifacts and membership, not
through a promise that the old slot remains searchable forever.

## Serving lifetime and backpressure required for compatibility

Two physical serving slots are sufficient for the current-only query contract
only with all of the following conditions. These are requirements for a future
candidate, not assertions that the current code already implements slot reuse.

1. The query's binding contains an exact generation and sealed slot revision.
   Resolve its non-authorizing object coordinates, acquire the selected
   adapter's shared guard, then begin the coherent read and verify current Core
   promotion, slot seal and live authority. Do not take an old repeatable-read
   snapshot first and later accept its obsolete slot seal after a writer reused
   the physical object. A changed binding fails; it is not silently switched.
2. Hold the guard across the entire projection callback, covering lexical reads,
   ANN nomination and exact hydration, until native transaction cleanup settles.
   The guard coordinates every runtime/process using that selected DB/object;
   a Python lock or process-local cache alone is insufficient. No DB snapshot or
   serving guard spans model dispatch or the gap between separate callbacks.
3. Promotion selects the already sealed standby without overwriting the former
   promoted slot. Existing readers can finish coherently; existing fresh release
   checks still reject stale output. After promotion, new old-generation reads
   fail and cannot indefinitely extend retirement custody.
4. Reusing the former slot requires exclusive exact-object custody and confirmed
   reader settlement. Expiry, caller timeout or cancellation request is not
   proof that a native driver call stopped. Failed cleanup retains custody and
   blocks reuse. Do not force release, evict a reader, allocate a third slot or
   turn uncertainty into success to make progress.
5. Busy or quarantined standby state defers the next maintenance attempt through
   the existing bounded worker/status path. The currently promoted slot remains
   usable when its source/authority facts remain current; canonical source CRUD
   never waits for slot cleanup. New source revision may make queries explicitly
   indexing-pending under existing rules until maintenance catches up. This is
   bounded resource backpressure, not a promise of uninterrupted fresh queries.
6. Current promoted membership, unfinished operations and their exact captured
   bases retain required artifacts independently of serving slots. Live callbacks
   retain native snapshot/guard custody. The research `pin()` helper is not a
   production durable-pin API. Canonical retirement can remove unshared private
   payloads while retaining content-free membership and effect evidence; it cannot
   remove current/base/unresolved payloads or claim to resolve uncertainty.
   Authorized source deletion still erases source-derived payloads. No generic pin
   service or automatic cross-route historical reclamation is added by this plan.

Current native guards are Job/object-specific: PostgreSQL nomination acquires a
shared transaction advisory lock in `models/native_vector_query.py`; Oracle
nomination uses its session-lock helper in the same relative module. Those
guards do not yet establish this proposed whole-callback slot lifecycle. The
next design must prove the changed guard identity, acquisition ordering and
cleanup duration for both engines rather than assuming the current locks suffice.

## Accepted ownership boundaries

The owner-approved 2026-10-31 amendments to ADR-161 and ADR-175 replace the earlier
proposal text. They govern exact logical inheritance, two serving slots, current-only
host-local queries, cross-process custody and separate operator DDL. Algorithm
recipes, experiment thresholds and this implementation sequence remain outside
architecture authority. No new ADR identity or normative companion was introduced.

## Remaining implementation evidence

The application-level two-slot cost is one immutable artifact plus at most two
serving-row placements per changed vector. Branespace must not trigger a full
index rebuild for each bounded update; ordinary native index maintenance remains
the engine's responsibility. Pin counts do not bound bytes, and an unfinished generation may retain
many completed batches before uncertainty. The research record explicitly
accounts for pinned sizes, standby references and whole pending generations.

Before production selection, prove cross-process slot custody, publication and
recovery with the current query tests, including a callback crossing promotion,
a retained controller used afterward, and a stalled reader that blocks only
safe slot reuse. Prove cold historical artifacts survive after both slots have
been reused; keep presentation cursor behavior unchanged. Public-only provider
and independent-app fixtures must cover the new exact API and all-five-adapter
logical contract. Oracle's original IVF 0.35 control remains a failed recipe
experiment. The corrected HNSW recipe passed the separate v7 quality/update
check below; production profile admission must identify the exact new recipe
and cannot silently relabel old IVF artifacts.

The original consumer trace was read-only. Subsequent native R&D evidence is
recorded below; production conformance remains separate from those experiments.

## Oracle fixed-recipe diagnosis after the custody prototype

A separate R&D diagnostic, frozen before execution, compared the original
membership-join query with a direct query over the same 256 current-only vectors.
Both retained the existing IVF8, target95, cosine, float32/16, top20 settings and
the same native index hint. No recipe, data, recall threshold or old failed
artifact was changed. Its contract SHA-256 is
`07d85741dfcc33eb3fa8e1a2d5de190013e2b9dacdc2eca2e68d9053d7721083`.

All eight query pairs returned identical ordered identities. Both used the real
IVF centroid/partition path, reading two of eight partitions and 111 candidate
rows. Recall was 0.65–0.70 for both forms, below the frozen individual minimum
0.90. The direct query used 37 logical buffers and the joined query 43; their
elapsed timings are not comparable because the joined measurement also includes
payload hydration and release checks. Independent native exact search reproduced
all eight Python top20 rankings with recall 1.0 and maximum distance disagreement
`5.2991577237371246e-08`; stored vector bytes were identical.

The original fresh index produced 77 candidates and recall 0.35. The second
build's different centroid result does not replace that failure or establish a
statistical quality guarantee. This bounded comparison establishes that the
membership join is not necessary for the observed failure: removing it does not
repair the fixed recipe on this corpus. Oracle documents that target accuracy
influences the algorithm's partition count; an explicit partition-probe setting
is a distinct search choice. See [Oracle IVF behavior](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/understand-inverted-file-flat-vector-indexes.html)
and [native index hints](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/vector-index-hints.html).

The diagnostic completed in 2.335 seconds on Oracle 23.26.3.0.0 with
python-oracledb 26.0.1. Frozen source/contract checks and native connection,
own-container and private credential-file cleanup passed. Evidence, captured
source, contract and launcher are under
`/private/tmp/brane-oracle-ivf-diagnosis-i0tgta7j/`; result SHA-256 is
`ab83275c0de3171d712b4b3e791c8b24ecba4094eeee8b89fe3899668274e243`.
The invocation was `.venv/bin/python -B /private/tmp/brane-oracle-ivf-diagnostic/run.py`.

No production native representation is selected. Two-slot custody and delta
placement remain a separate surviving hypothesis; they cannot fix this native
quality failure. A different Oracle search recipe requires its own frozen
quality/work experiment and exact recipe digest under the existing native
capability admission. That choice does not itself require a new ADR identity.
Physical slot reuse and logical base inheritance still require the bounded
ADR-161/175 and public seed-contract correction proposed above. Keeping the
current per-generation copy implementation unchanged would leave its measured
corpus-sized update work unresolved; it is not a completion alternative.

## Corrected Oracle recipe: historical v6 candidate

The following rationale and frozen v6 gate describe the earlier research
contract. The explicit owner direction and completed v7 result above/below
supersede its internal observation and manual refresh prerequisites.

The owner authorized research into correcting the existing supported Oracle
behavior, not adding another simultaneously admitted native profile. The next
single candidate replaces IVF8/target95 with unquantized cosine HNSW, neighbors
16, construction frontier 64 and explicit query frontier 64. These graph bounds
match the separately exercised PostgreSQL candidate; that is a starting rationale,
not cross-engine evidence. Exact float32 bytes, dimensional semantics, quality
thresholds and selected-database ownership remain unchanged. A production change
would require a new exact index-recipe identity/digest and explicit admission;
the current IVF identity must never silently acquire HNSW behavior.

Increasing IVF probes was considered. Two probes failed the radial control; fewer
than all eight partitions can still exclude its nearest points, while probing
all eight deliberately visits the complete population. That is not the intended
correction. HNSW avoids this particular centroid-selection failure mode, but its
DML journal introduces a distinct work obligation. Oracle supports explicit
incremental graph refresh and online graph construction. The candidate measures
incremental refresh on the private slot before publication; it cannot count a
growing exact journal scan as bounded ANN work. See [HNSW transaction and refresh semantics](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/hnsw-index-architecture-transaction-support-and-persistence.html),
[refresh API](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/rebuild_index.html),
[HNSW parameters](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/hierarchical-navigable-small-world-index-syntax-and-parameters.html),
and [explicit query frontier](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/approximate-search-using-hnsw.html).

### Frozen Oracle corrected-recipe gate v6

This is a new fixed R&D experiment, not a retry of the rejected IVF gate or a
production architecture decision. Run N=256, then N=4,096 only if the smaller
case passes. Use the existing deterministic scope-B float32/16 cosine corpus and eight
queries, with 32,768 historical and 192 unpublished artifacts retained separately
from exactly two current serving tables. Check original immutable custody bytes
cold; do not scan history during nomination. Build both indexes once with HNSW,
neighbors16/efConstruction64, target95, parallel1, ONLINE, without quantization or
offloading. Every query uses explicit efSearch64, top20 and the named HNSW index.

Use one fresh cached Oracle23.26.3 fixture, capped at4GiB/two CPUs/1GiB shared
memory, with a fixed128MiB vector memory pool set only inside that disposable
instance. Record actual memory admission and native versions. No existing
service configuration changes. Preserve five-second query,120-second per-index
build/refresh and300-second ready-fixture deadlines; stop on the first failed
quality/work case, without increasing limits or changing the recipe.

Process exactly2*N new outputs in32-source pages: one full replacement pass,
then tombstone each page and restore farther replacements. The standby catches
up the preceding completed page, then applies the next page. After committed
private DML, invoke one explicit INCREMENTAL refresh before its seal can become
promoted. Capture refresh time/work separately and include it in cycle totals.
Final catch-up leaves both slots current. Then perform one scheduled FULL refresh
per index, charged as at least2*N additional live-vector visits; do not assume
automatic native repopulation is free or absent. This is native quality/cost
research; existing custody experiments separately cover the production protocol.

Quality checkpoints are initial control,N/2 outputs,N outputs,first tombstone,
2*N outputs and after scheduled refresh. Each checkpoint runs all eight queries
once plus two repeats. Preserve individual recall>=.90, repetition mean>=.95,
20 unique eligible results, exact returned bytes,<=1,280 payload bytes, four data
dispatches,<=max(4,096,2*live) observed candidate output rows,<=65,536 logical reads
and zero reported spill. Count transaction/guard/instrumentation statements
separately. Require a real HNSW operation and reject an exact full serving-table
distance scan; history must never enter its plan. No query initiates refresh.

Collect executed plan statistics, direct session logical/physical/redo counters,
whole-instance counter deltas including background work, physical segment sizes
and available vector/journal metadata in separate initial-build,publication,
incremental-refresh,query and scheduled-refresh windows. Global deltas include
unrelated internal database background work and are reported as observed totals,
not precisely attributed foreground cost. Exposed plan rows do not establish an
internal graph-distance bound; unavailable graph/journal metrics remain unknown.
An HNSW label cannot prove journal work is absent. If observable counters cannot
distinguish bounded graph work from growing exact journal work, feasibility
remains unverified rather than passing. Compare per-output work at both N and
their bulk-build controls; no constant-time or all-scale guarantee is inferred.
Before advancing to N=4,096, require both exact index/journal catalogs and observed
full-refresh checkpoint progress. A private page changes at most64 vectors
(32 catch-up plus32 new), so its conservative bounded journal allowance is128
insert/delete records and2 commit records after refresh. Missing metadata or a
larger physical journal stops as `unverified_work`; physical retained rows are
not assumed to be current query work or zero work. Full checkpoints advancing
during incremental-only windows must be accounted explicitly before progression.

Freeze source and this block before entry; preserve partial failure evidence and
verify source integrity, native close, own-container removal and private0600
credential deletion afterward. A candidate pass supplies research evidence for
the exact versioned recipe proposal only, not release qualification or authority
to amend the public inheritance contract. No automatic alternative follows failure.

<!-- End frozen Oracle corrected-recipe gate v6. -->

### Oracle v6 setup prerequisite, before candidate entry

The first fresh v6 fixture did not reach index construction or ANN queries.
The cached Oracle 23.26.3 image initializes `vector_memory_size=0`; attempting
the frozen 128 MiB allocation dynamically failed. A separate setup-only
diagnostic located the failure at the CDB root and preserved the complete
numeric error chain, `ORA-02097` / `ORA-51950`. Its initial root SGA was 1.5 GiB,
with a 512 MiB PGA target. This is an initialization prerequisite, not measured
ANN quality, work, or evidence of insufficient memory for this recipe.

Oracle's [ORA-51950 documentation](https://docs.oracle.com/en/error-help/db/ora-51950/)
requires nonzero vector memory at initialization. The permitted fixture
correction writes exactly 128 MiB to the fresh instance's SPFILE, restarts only
that owned instance, and verifies the same root allocation and PDB quota before
candidate entry. The [vector-pool documentation](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/size-vector-pool.html)
distinguishes the root allocation from the PDB usage ceiling. No SGA, PGA,
container, recipe, or quality ceiling is increased. A deployment using this
candidate would need to satisfy and verify this operator-owned prerequisite;
runtime feature plugins would not change instance memory configuration.

The diagnostic artifact is
`/private/tmp/brane-oracle-memory-admission-uidk4b4f/fixture-result.json`.
Its own container and temporary credentials were removed. `receipt_valid=false`
records failed admission; it must not be presented as a candidate pass.

The corrected startup in `/private/tmp/brane-oracle-slots-v6-ncj_rdm8` admitted
exactly 134,217,728 bytes at both root and PDB; restart and service readiness took
6.65 seconds. Both N=256 HNSW indexes were built, but the catalog observer then
failed before the first quality checkpoint: python-oracledb 26.0.1 returned
`DPY-3021`, unsupported OSON version, fetching the two documented JSON metadata
columns. Both native connections, the container and credentials were closed or
removed, and captured source was unchanged. This is partial build evidence only.
The observer correction uses `JSON_SERIALIZE` with `VARCHAR2(4000)` and
`ERROR ON ERROR`; it neither truncates metadata nor substitutes missing journal
evidence. The candidate recipe and frozen gate remain unchanged.

### Oracle v6 observed stop and disposition

The next fresh capture,
`/private/tmp/brane-oracle-slots-v6-ocv9_4iz/native-result.json`, completed its
measurement in 4.40 seconds with `status=unverified_work`. Both exact HNSW graphs
contained 256 vectors and reported 86,120 bytes each. Both documented shared
change-log journal tables were verified by native object identity and contained
zero rows. The separate transaction-commit journal references were unavailable
through the documented metadata keys. The checkpoint catalog was empty at this
initial observation. The frozen initial observability gate therefore stopped
before any quality query, publication, refresh, or N=4,096 case; no quality or
churn conclusion follows from the successful builds.

Unlike the documentation's availability restriction, this Free instance did
return graph-view rows and numeric query-distance counters. Their existence does
not establish their completeness or replace missing journal/refresh evidence.
No unavailable metric was converted to zero. The actual executed-child observer
was also tightened before this capture to use the workload session's exact
previous SQL id, child and container, instead of timestamp ordering among cursors;
the early work stop means that observer did not yet receive native query proof.

The fixture's `receipt_valid=true` confirms captured-source integrity, normal
child completion, both native connections closed, and own-container/private
credential cleanup. It does **not** mean the candidate passed. All earlier
failed setup and observer artifacts remain preserved. The HNSW recipe is not
selected by that v6 result, and the failed production IVF descriptor was not
silently relabeled. The later explicit owner direction above superseded the
internal-observation prerequisite and authorized the simple v7 check below.


## Oracle v7 ordinary native quality and updates

The owner-directed simplified gate was frozen before implementation at
`/private/tmp/brane-oracle-slots-v6/contract-v7.md`, SHA-256
`8e5c34d5eb1f1876c0535899f21b2a955224850a5fe9084a14079078d3f6b9f6`.
It preserves the HNSW recipe (16 dimensions, FLOAT32 cosine, 16 neighbors,
construction/search factors 64, target accuracy 95), quality thresholds and
fixed 128 MiB vector pool within the 4 GiB/two-CPU fixture. It removes optional
internal observer prerequisites under the owner's explicit direction, and uses
ordinary committed bounded DML without manual per-page index rebuilds.

[The native result](/private/tmp/brane-oracle-slots-v7-zdm0v5k1/native-result.json)
reports `passed_bounded_quality_and_updates` in 8.635 seconds on Oracle
23.26.3.0.0 / driver 26.0.1. Both N=256 and N=4,096 ran 168 queries: eight
queries repeated three times at seven initial/private/promoted checkpoints.
Every query returned 20 unique eligible references and the exact original
FLOAT32 payload (at most 1,280 bytes), with individual and per-repetition mean
recall 1.0. Maximum inclusive query times were 0.0902 and 0.0107 seconds.
The 32-source replacement, tombstone and restore pages preserved the active
view before promotion and produced private row counts N, N−32 and N.
Immutable historical/unpublished artifact custody remained intact.

Two-index construction took 2.687/1.935 seconds and owned-object retirement
0.320/0.334 seconds. The [fixture receipt](/private/tmp/brane-oracle-slots-v7-zdm0v5k1/fixture-result.json)
confirms unchanged captured source, closed native connections, removed unique
container and removed private credential file. The earlier first v7 attempt
(`/private/tmp/brane-oracle-slots-v7-3w1zdok9`) failed with ORA-01466 after DDL
before producing quality evidence. Explicitly settling the setup/validation
transaction before starting each fresh read-only query fixed that harness
boundary; no quality retry loop, recipe adjustment or threshold change was used.

This establishes the chosen native recipe's bounded search/update feasibility.
It makes no claim about native internal graph work or arbitrary corpus sizes.
Actual v1 adapter integration, exact profile identity/admission, all-process
callback guards and whole product indexing remain required implementation work.
