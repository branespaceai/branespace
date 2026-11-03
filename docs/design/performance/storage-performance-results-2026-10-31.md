# Storage performance correction: results

Date: 2026-10-31. Status: implementation complete with focused verification. Mode: R&D.

This summarizes the [approved plan](storage-performance-plan-2026-10-30.md) and
[execution evidence](storage-performance-execution-2026-10-30.md). It is not
architecture authority, release qualification, or a live rollout receipt.

## Implemented architecture

- One selected storage runtime owns bounded, reusable physical connections across
  its facets. Operations borrow short leases; callbacks and external effects do
  not retain them. Shutdown settles consumers before closing the shared owner.
- Coherent observations share immutable raw facts. Retained facts have bounded
  memory and exact dependency, store, history and artifact identities. Changes,
  rollback, uncertain outcomes, failed cleanup and independent commits retain
  their explicit invalidation/currentness behavior. Permission decisions are not
  cached approvals.
- Current intake, source cardinality, notification and scheduler projections
  replace repeated reconstruction of unrelated history. Page/title, source and
  Memory reads use bounded sets. MCP currentness reuses facts already loaded in
  the same snapshot while public detached-fact checks still reacquire them.
- The unreleased vector v1 contract now supports immutable artifact sharing,
  logical inheritance, atomic batch receipts and bounded native serving-slot
  reuse. Ordinary compatible updates apply their changes without copying the
  entire base corpus. PostgreSQL and Oracle retain at most two native serving
  indexes per exact scope; query, publication and retirement custody remain
  separate. Other adapters retain their admitted exact-search strategies.

Business logic consumes provider-neutral contracts. SQL, drivers, projections
and connection mechanics remain in storage adapters. Plugins retain declared
record behavior and authority-local storage contracts. Separately owned external
databases and startup infrastructure admission remain distinct from feature
activation.

The current shared connection profile admits two active root operations, one
additional read lease per root and one independent confirmation lease: at most
five physical connections per selected owner. Ordinary admission allows up to
16 waiting callers, uses FIFO ordering and times out after at most two seconds.
Shared raw-fact retention is bounded to 64 entries and 16 MiB, including pending
publication. These limits are explicit rejection/backpressure boundaries, not
unbounded queues or promises that arbitrary workloads never wait.

## Representative measured changes

These are different named scenarios, not interchangeable percentages or native
latency benchmarks. The original 99.5% estimate is not an acceptance threshold.

| Scenario | Before | Corrected observation |
| --- | ---: | ---: |
| Warm one-message indexing: additional physical opens | 58 | 0; three live handles in that warmed scenario |
| SQLite intake after 1/32/512 terminal owners | 18/359/5639 reads | 5/5/5 reads |
| SQLite title page with 1/8/32 conversations | 14/42/138 reads | 12/12/12 reads |
| SQLite idle scheduling | 46 reads, 2 commits | 10 reads, 0 commits |
| SQLite Memory observe | 833 reads | 583 reads |
| SQLite Memory recall | 336 reads | 273 reads |
| SQLite protected-resource invocation with a current OAuth credential | 3676 SELECT/WITH trace events | 679 SELECT/WITH trace events |
| SQLite protected-resource invocation including OAuth refresh | 3783 SELECT/WITH trace events | 727 SELECT/WITH trace events |
| Saved MCP observations, three read variants | 21/22/21 reads | 12/13/12 reads |
| MySQL intake routing query at 512 settled owners | 1033 measured row reads | 9 measured row reads |
| SQLite plugin inspection at 512 unrelated generations: old latest / absent plugin | 2136 / 2066 VM steps | 92 / 15 VM steps |

The OAuth rows count SQLite trace callbacks classified by their leading SQL word,
not Python driver calls, preparation calls, rows, table accesses or page reads.
The refresh figure is 479 SELECT plus 248 WITH trace events. The collector does
not independently count Python execute calls; trigger activity can repeat trace
events, and WITH is classified as a read without parsing its statement body.
The measured action includes invocation preparation, authorization, automatic
refresh and resource dispatch. Setup/sign-in and final assertions are separate,
but both refresh captures include one in-flight test-fixture inspection that
opens/closes a SQLite connection and reads authorization history. Its SQL share
was not isolated, so 727 is not an exact production-only execution count or a
measurement of the token-refresh routine alone. These qualifications correct the
earlier abbreviated OAuth labels; the recorded captures are unchanged.

A subsequent [direct Python execution audit](oauth-python-execute-audit-2026-10-31.md)
isolates the refresh scenario: 1,226 product `execute()` calls, including 710
reads, plus four `executemany()` calls. The excluded fixture contributes 22
`execute()` calls, including 17 reads, reconciling the 727 read trace events.
It identifies substantial remaining repetition, including 138 identical reads
within unchanged transactions; the improved totals above do not establish that
the remaining SQL is necessary. The audit records the full statement/phase
breakdown and distinguishes measured work from unimplemented savings.

The subsequent [OAuth corrections and identical rerun](oauth-call-reduction-2026-10-31.md)
reduce those product counts to **588 `execute()` calls and 193 reads**, with four
separate batches and the same excluded fixture calls. Identical reads repeated
within an unchanged transaction fall from 138 to zero. The follow-up records
remaining authority checks, adapter verification and evidence limits; the older
trace-count rows above remain historical measurements.

The full SQLite one-message indexing scenario currently uses 570 reads and 20
commits across its distinct durable/effect boundaries. The final warm-observation
change alone reduced 586 to 570 reads; it is not presented as eliminating all SQL.
Required native confirmation, durable receipt and effect-boundary reads remain.
Native VECTOR/ANN internal algorithms are trusted as directed; unavailable
internal counters are not a capability failure or an admission requirement.

## Integrated and plugin evidence

One disposable home and one selected owner served four overlapping canonical
Agent turns, installed LocalVector indexing and retrieval, four competing
scheduler claimers, and actual OAuth refresh against deterministic socket/vault
fixtures. All turns completed, the vector query returned its target, exactly one
scheduled occurrence was reserved, and refresh committed once. Peak physical
ownership was five handles. Nine checked effect boundaries held no current-context
lease; all leases, waiters and native handles drained at shutdown. Seven distinct
transports were used over the run, which is separate from the simultaneous peak.

The packaged startup-provider test exercised real inert inspection, admission,
CLI initialization, batched titles, borrowed closure, absence of fallback and
refusal after owner closure. External plugin tests covered actual installed CRM
queries, ownership isolation, no mirroring, no local fallback, changed connections,
revocation, regrant and uncertain outcomes without replay.

The mixed rehearsal covers scheduler reservation, not scheduled Run dispatch.
Model responses, sockets and vault storage are controlled fixtures; this is not
a live-provider latency or release test. Native personal execution after a
history transition remains an existing explicitly refused profile. Admitted
historical title reads and that refusal were both verified on PostgreSQL.

The replaced vector v1 representation has no legacy compatibility path, as
approved. Forward migration refuses populated legacy vector storage rather than
silently converting it. Tests use disposable stores; the live development home
and installed plugins have not been reset or activated by this work.

## Native verification status

Each result applies to its recorded scenario and frozen source. New native
catalogs require their own admission proof; a pass on another engine is not a
substitute. Exact commands, hashes, failures and cleanup receipts are in the
execution ledger.

The final MCP same-snapshot change also receives one portable actual-driver
regression on each adapter. This verifies that the selected snapshot performs
one canonical hydration while later detached-fact currentness still rereads.

Each cell describes focused evidence on its recorded source. Passed does not
imply that every variant or whole-action cost was measured.

| Workflow | SQLite | PostgreSQL | MySQL | Oracle | SQL Server |
| --- | --- | --- | --- | --- | --- |
| Shared ownership and coherent facts | Passed; contention and concurrency measured | Native lifecycle/currentness passed | Native lifecycle/currentness passed | Native lifecycle/currentness passed | Native lifecycle/currentness and final mutation-clock replay passed |
| Intake and titles | Passed; bounded acquisition measured | Native intake and initial/historical titles passed | Native integrity/title and corrected indexed path passed | Four intake cases and title passed | Native title and complete intake semantics/work passed |
| Context selection | Actual Basic scenario and bounded acquisition passed | Native semantics and long keys passed | Native semantics, Unicode and null cases passed | Native semantics and indexed acquisition passed | Native semantics and corrected work diagnostic passed |
| Memory | Observe/remount/recall/forget and rebuild passed | Installed plugin, rebuild, revocation and archive passed | Native bounded rebuild passed | Installed plugin and bounded rebuild passed | Native bounded rebuild and payload custody passed |
| Scheduler | Idle reads reduced; no idle commits; predecessor backfill passed | Native head integrity/deletion passed | Native head integrity/deletion passed | Native head integrity/deletion passed | Native current-head/transaction/integrity contract passed |
| OAuth | Ordinary/refresh effects, uncertainty and bounded decode reuse passed | Snapshot/currentness and uncertainty passed | Native clock/currentness/raw-graph case passed | Native clock/currentness/raw-graph case passed | Final native clock/currentness/raw-graph case passed |
| MCP/Profile | Preparation/revalidation, callback authority and hydration passed | Portable hydration/currentness passed | Portable hydration/currentness passed | Portable hydration/currentness passed | Portable hydration/currentness passed |
| Notifications | Projection, corruption, backfill and bounded page passed | Native behavior/backfill/archive passed | Native behavior/backfill/archive and installed admission passed | Behavior/page/backfill and normal-profile archive passed | Current behavior/backfill and final native archive passed |
| Vector/relevance | Incremental exact-search lifecycle, authority and custody passed | Two-slot HNSW lifecycle, retirement and restoration passed | Exact-search artifact lifecycle and archive passed | HNSW/query adversaries, populated vector Pump and retirement archive cases passed | Eight artifact cases, custody, typed keys/backfill, bounded 0/32 currentness and current archive passed |
| Independent plugin apps | Public CRUD/CAS/version/tombstone/isolation passed | Six native public-app cases passed | Six native public-app cases passed | Six native public-app cases passed | Six native public-app cases passed |
| Plugin-only latest-generation inspection | Exact semantics and indexed lookup passed | Native semantics and indexed lookup passed | Native semantics and indexed lookup passed | Native semantics and indexed lookup passed | Native exact semantics, key custody and seekability passed |
| Final current-schema admission and archive | New forward index checked locally | Current catalog/admission/archive passed | Current catalog/admission/archive passed | Current catalog/admission/archive passed | Final 0041 catalog/admission/archive passed |
| Combined workload | Four turns, vector indexing/query, scheduler reservation and OAuth refresh passed | Not run combined | Not run combined | Not run combined | Not run combined |

Native whole-action OAuth, MCP and Memory cost was not measured uniformly across
engines. Contract passes establish the named behavior, not a universal reduction
percentage. Native ANN internal counters are not required. Oracle's corrected
notification and both binding-retirement archive cases passed under normal
admission. Its final inspection index also passed independent catalog comparison,
indexed native lookup and current-schema archive replacement.
SQL Server's frozen-source lookup had no suitable indexed source predicate;
source inspection and growth at 32 unrelated sources established a concrete
application query defect. Its correction uses the existing full-value hash
coordinate pattern while retaining complete value comparisons and source guards.
The first SQL Server computed-key implementation remained non-seekable, including
in an isolated key-only native query. A transactional probe proved that ordinary
stored binary keys restore unhinted index seeks with the same full-value checks.
Forward migrations 0040/0041 now derive those keys in the existing guarded insert
and refuse caller assignments or updates, without another read or write. Fresh
initialization and populated 0039-to-0041 migration passed, and two independent
catalogs matched. Final native archive, exact plugin lookups and the bounded
source replay passed under the installed profile. The latter preserved exactly
three application fact queries, full currentness semantics and owner limits at
0/32 unrelated sources. Natural plans varied, including small-fixture scans;
separate executed plans proved unhinted seeks and diagnostic seekability. No
production hint was added. The final-source 512-row work scenario was not run;
earlier attempts exceeded their bound during fixture construction. No constant
native row-read cost or 512-row pass is claimed from the bounded replay.
The final caller audit also found that plugin-only inspection could scan unrelated
generation history on all five engines. An adapter-owned plugin/latest-order
index closes that access path under the existing port. Exact full-value checks
and optional authority/corpus filters remain; no cache or service was added.

The final combined replay includes the MCP correction and SQLite’s later
plugin-inspection index. It passed in 14.531 seconds with the same five-handle
peak, one owner and nine lease-free effect boundaries. Frozen Core and LocalVector
source hashes remained unchanged. Subsequent production changes are confined to
SQL Server's migration registration, profile and 0040/0041 resources; the Core
paths and LocalVector code exercised by the combined replay remain unchanged.

## Review and source checks

The substantive review corrected a remaining same-snapshot MCP reread, stale
recovery fixtures and native admission mismatches without relaxing capability,
history, catalog or uncertain-outcome boundaries. The ADR-175 editorial review
preserved its decisions while returning the text to its bounded review length.
Fifty-nine focused governance checks passed. The current architecture policy
check passed with advisory warnings; Ruff passed on 895 task-changed Python files.
Test discovery/inventory accounts for 25,199 tests in 1,949 modules; this is
inventory validation, not execution of the exhaustive suite.

The approved correction and its focused verification are complete. Final source
review, inventory reconciliation and owned disposable cleanup are complete.
The exhaustive product suite, release qualification, dependency repins, artifact
publication and live-home activation were not performed. The measured scopes and
unrun variants above remain explicit limits of this R&D evidence.
