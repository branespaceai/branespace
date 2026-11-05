# Bounded current-state reads

**2026-11-04 correction:** further performance checkpoints are gated on repairing
the confirmed behavioral regressions. The [review and repair inventory](#regression-review-and-repair-inventory--2026-11-04)
below supersedes any implication that a lower statement count establishes a
working composed system. The earlier dated read-model record remains historical.

**Earlier November 5 review:** the listed regression repairs are verified; the
[new timeout and fixture review](review-2026-11-05.md) extends this inventory.
Native handoff denial closes as a known failure, and a losing cancellation
attempt cannot hide an acknowledged completed answer. The whole SQLite Memory
class passes 103/103; the focused native follow-ups pass on all five engines.
The fresh Memory capture is 31 operations, 617 executes and six batches. The
dated regression ratchet passes; the separate 19-operation target still fails.
These results close the listed repair inventory, not the performance goal or
whole-product qualification. Earlier broader readiness claims remain withdrawn.
The [consolidated standing and manual retest scope](storage-performance-results-2026-10-31.md)
now collect the fresh Memory/OAuth measurements and remaining work; this document
retains the detailed repair evidence.

The additional legacy turn-inspection failures are now repaired. Their synthetic
fixture omitted the canonical turn required by the real model authority path.
Inspection and its debugging-history consumer now execute the public conversation
lifecycle; all ten cases pass without changing a production authority check.
The pristine `4916c3346` failures and final results remain separately recorded.

Date: 2026-10-27. Mode: R&D. Status: implementation in progress.
This is a design record, not architecture authority or release qualification.

Current checkpoint: ceremony, activation, source inputs and resource-custody
projections are implemented, with explicit phase acquisition and independent
confirmation. The SQLite whole-refresh regression passes at 23 reads across
successive rotations. Native query planning and repeated writer-witness calls
remain open; see the [current measured evidence](persistence-audit.md).

## Decision and reason

Adopt incrementally maintained current projections, explicit ownership of each
observation phase, and pure validation of the facts loaded for that phase.
The evidence in [the persistence audit](persistence-audit.md) establishes two
different defects: repeated acquisition of the same facts, and reconstruction
whose cost grows with historical revisions. Transaction-local reuse addressed
only part of the first defect. Even the subsequent 1,613-read refresh remains
far above the target and still grows with each completed operation.

The next correction changes the read model. It does not add another completed
result cache, a separate database, asynchronous projection worker, message bus,
ORM, or database-specific materialized-view service. Ordinary tables in the
selected database are sufficient. Their owning persistence adapters maintain
them in the same transaction as the canonical event and affected graph.

This implements existing accepted authority:

- [ADR-002](../../adr/decisions/substrate/ADR-002-event-ledger-truth.md) permits
  mutable projections for efficient reads and state-machine enforcement.
- [ADR-160](../../adr/decisions/governance/ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md)
  and its [contract](../../adr/companions/2026-09-06-oauth-authorization-v1-contract.md)
  admit rebuildable OAuth authorization, operation, lease, pointer, quarantine
  and readiness projections. Registration publication already requires atomic
  event and current-pointer maintenance.
- [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
  requires normalized facts, coherent snapshots, atomic projection maintenance,
  exact storage/history identity and explicit uncertain outcomes on all engines.

No new canonical identity, authority source or kernel policy is introduced.

## Current reads and historical inspection

A current registration or selection read needs its slot revision, exact current
record, introducing event, current canonical slot head, graph and required
parent coordinates. It does not need all superseded selections or all of their
registration histories. Queries must use selective indexes, not merely hide a
historical scan behind `LIMIT 1`.

Historical lookup validates the requested historical record. Explicit audit and
rebuild validate the complete lineage. Rebuild is a writer operation; an ordinary
read must not repair missing evidence or silently promote an unverified row.

The integrity basis is the admitted adapter, controlled atomic writers,
database-enforced append-only events and exact current provenance checks.
A projection is not an independent assertion that authority is valid. Current
source, connection, permission, runtime, deadline and effect fences remain with
their owners. Recognized history replacement still invalidates old sessions.
This does not claim protection against a hostile database administrator or every
out-of-band same-history rollback.

This changes one deliberate inspection boundary: damage to a superseded graph
is detected by inspection of that record or full audit/rebuild; it need not make
every unrelated current read reconstruct the damaged historical graph. Damage
to evidence selected by a current read must still fail that read. Regression coverage must
test both behaviors explicitly rather than deleting the corruption scenario.

Bounded routing pages enumerate independently maintained root and head rows.
Losing either row is detected. Coordinated out-of-band deletion of both rows for
an older profile can omit it from a page while the latest global frontier still
matches. An exact lookup of that profile and explicit full inventory audit reject
the inconsistency. Controlled canonical append updates all these rows atomically
and cannot produce that state. The bounded page does not claim to audit the whole
catalog against arbitrary direct database mutation; focused tests cover this
distinction explicitly.

## Phase ownership

Evolve the existing coordinator and storage session rather than add a parallel
generic context. Acquisition of database facts is explicit. A local protocol
check of request shape, operation identity or encoding does not independently
open a storage session. Pure validators can run repeatedly on supplied facts.

The complete refresh is not one phase. Credential-vault access, DNS/network
dispatch, provider response, durable candidate creation and publication are
separate boundaries. No SQL transaction remains open across external work.
After such a boundary, acquire fresh bounded facts before the next effect.
Clock and runtime checks remain live; a fact snapshot is not a cached grant.

In particular, retain the committed-frontier check for published runtime sources;
an older SQL snapshot cannot prove that the live runtime publication is current.
An uncertain dispatch, credential write or commit is not an instruction to retry
the whole refresh.

Bounded getters are an intermediate result, not the complete phase design.
Calling a 17-query selection getter independently at every nested guard still
multiplies round trips. The next phase loader must acquire the current
authorization, selection, source, activation and grant evidence as a bounded set
through the owning adapter, then supply those facts to the existing validators.
It must also share the phase's storage admission rather than open nested
sessions. Cold-read projections remove history growth; set-based phase loading
removes repeated acquisition within that valid scope. Both are needed for the
full-refresh budget.

## Complete slices and removal obligations

1. Registration and selection: atomically maintained current slots, indexed
   exact current/history reads, explicit lineage audit/rebuild, and all-adapter
   parity. Remove ordinary `_lineage` reconstruction from these paths.
2. Refresh coordination: distinguish local protocol checks from durable authority
   acquisition. Keep acquisition at actual effects and writer transitions.
3. Recipient acceptance: bounded rejection evidence, separate from complete
   resource custody inspection needed by disconnect and uncertain-effect recovery.
4. Ceremony: normalized current authorization and exact operation facts. Do not
   serialize `AuthorizationCeremonySnapshot`: its historical tuples grow without
   bound. Introduce explicit current and historical reads, then replace ordinary
   consumers and retire their historical replay and SQL-dependency caches.
5. Apply the same measured current/history distinction to routing, indexing,
   conversation/context and queue reads identified by the audit. These are
   separate owners, not justification for a universal cache or projection engine.

Each slice must work through its normal interface, including a fresh session,
before the next optimization is measured. A new representation that leaves the
old ordinary read path in place is not a completed replacement.

## Acceptance evidence

The full-refresh target remains **at most 39 SQL read statements**, approximately
99.5% below 7,999. A small registration result alone does not meet it.

For current reads, use histories of 1, 10, 100 and 1,000 revisions, cold store
instances and reopened connections. Measure statement count, fetched rows,
query plans/work and elapsed time; exclude fixture construction explicitly.
History size must not increase the current read's result set or reconstruction
work. Report metadata/eligibility queries separately rather than hiding them.

Challenge current event/graph corruption, missing and stale projections,
publication/retirement/clear, stale compare-and-set, savepoint and transaction
rollback, rebuild, recognized history replacement, permission revocation at
effect boundaries, time expiry and uncertain outcomes. Native tests must use
disposable databases. Adapter-shape tests and SQLite timings are not native
transaction, query-plan or latency evidence.

The full refresh, native adapter qualification and broader owner corrections
remain open until their measured evidence is recorded in the audit.

## Queue snapshot acquisition

The queue correction implements the existing
[ADR-134](../../adr/ADR-134-durable-agent-session-and-conversation-turn-boundary.md)
conversation owner and ADR-175 selected-storage boundary. It introduces no
canonical object, authority source, durable projection or architecture decision.

All five adapters expose a fixed `snapshot_facts(session_id)` operation under
their existing `_native_operation` boundary. That boundary freshly admits the
principal and current history, shares the exact conversation ownership check
only among nested reads in that operation, and clears the observation on exit
or failure. The fixed composition reads control and its reviewed sequence once,
then acquires the current input, route and referenced-turn facts through their
existing validators. Generic getters and nested turn-owner admission remain
unchanged; no reader-lifetime or time-based cache is added.

The immutable result contains state needed for reconciliation, without command
content or effect authority. Reconciliation decisions are pure. A display read
that needs a change closes its readonly snapshot, reacquires facts in a writer,
and derives the changes again. Any change, including a pause-only control update,
requires fresh final display facts. Commands are materialized afterward so an
input that just completed can leave the active list before its old content is
consulted. Existing claim/enqueue writers retain their focused getter sequence;
they do not repeat a complete display snapshot after already reading the session.

A separate admitted `ledger_is_empty()` read requires absence from both canonical
input events and the input projection, without filtering history, principal or
terminal state. Only that conservative negative result avoids an idle writer.
Any canonical or projected candidate takes the existing writer recovery path.
An enqueue after the negative snapshot remains visible to the next tick; the
negative observation is neither retained nor used for dispatch.

The disposable SQLite action with five empty conversations measured 66 reads per
queue snapshot, down from 136 after identity batching (274 before it). Exact SQL
repetitions fell from 112 to 42. Three actual idle backend ticks each performed
13 reads and no writer commit; the prior writer path used 12 reads and one commit.
The additional readonly exit admission is counted, so this part is a writer
contention improvement, not a query-count reduction. Remaining nested history
and resource checks, and historical candidate growth, are separate unresolved
work. These are focused R&D measurements, not release qualification or a claim
that native engines have the same counts.


## Regression review and repair inventory — 2026-11-04

R&D, not release qualification. The independent review examined committed
`2d473e163a816b087d817f99a79022276ab59a33` and pristine Git archives around the
reported introducing commits. Each archive was verified against every tracked
Git blob after testing; standard runners reported no foreign loaded project
modules. Exact selectors, before/after results, source-integrity checks and
qualifications are preserved in `/private/tmp/brane-fable-review-b6k_fi00/review.md`.
The review's 181 executions include repeated helpers and subtests; its failure
records must not be subtracted from that number to manufacture a pass count.
No product or test source was changed during the review itself.

**Decision:** the core findings are confirmed. Repair the complete writer paths,
cancellation ownership/classification and native handoff authority before
accepting further performance checkpoints. Keep the mutation guards, real grant
revocation, plugin lifecycle and the fixed Memory operation budget. A passing
Memory fixture does not establish that skills, Computer or artifacts work.

The disagreements and qualifications matter:

- Editing an unactivated source manifest does not replace its loaded release.
  ADR-016/118's pre-existing loaded-release decision already permits that edit;
  lifecycle changes and actual handler substitution remain authoritative.
- A proven rollback establishes that the attempted transaction did not commit.
  It does not establish successful cancellation, or erase a possible prior
  provider effect. Acknowledged revocation and known terminal outcomes must be
  distinguished from genuinely uncertain effects or commit acknowledgements.
- The late-cancellation branch had an independent reproduction: a live
  cancellation attempt without a durable request was correctly rejected, but
  publishing that no-effect result after worker return lost normal Run
  completion. The repaired owner now preserves that completion and finishes a
  real durable cancellation through the existing CAS. The earlier Recall
  cancellation-publication test did not cover this loser; dedicated cases below
  distinguish rejection, stale revision, revocation and concurrent worker reaping.
- The two hardcoded diagnostic scripts cannot establish pristine baseline
  behavior. Their recorded candidate-only use is not itself proof of a false
  baseline claim. Every future comparison must identify and verify its sources.
- Missing literal approval labels do not establish missing owner approval.
  Changed semantics still need traceable authorization and Accepted authority;
  neither a passing test nor a new assertion supplies it.

### Single repair inventory

The origin column distinguishes passing-before/failing-after proof from source
history. An untraced origin remains a defect to resolve, not an excuse to leave
it red. This inventory covers reviewed failures and previously recorded open
items; it does not claim an exhaustive repository test result.

| Module or behavior | Origin evidence | Repair status |
| --- | --- | --- |
| Saved-catalog readiness after read cleanup | Restored cleanup-delay test fails on the repair candidate before the fix. The enclosing admitted reader was introduced by `dd129000a`, by source history rather than first-failure bisection. | Expiry is checked after all owned read contexts close, against the original wall/monotonic deadline. No SQL is added. The complete five-case saved-catalog module passes, including lost cleanup, expiry and real connection/selection mutation. |
| Catalog runtime/reader test hooks | Eight failures reproduce from pristine `03123a00f`; source-only history points to the admitted-read and combined-catalog changes in `dd129000a`. | Fixtures now pin selected history, observe the actual phase owner and inject canonical-decoding failures at the combined read. All 25 original cases pass; no denial, rollback or expiry expectation was relaxed. |
| Catalog fixture lifetime and native DNS | Both complete catalog modules reproduce 27 errors in pristine `03123a00f`: after the first test, shared selected storage is closed. Oracle tracing separately reaches a `TypeError` in its native connection under the globally replaced fixture resolver. First-failing commits remain untraced. | Each catalog test owns its runtime; supplied runtimes retain their explicit owner. The gateway fixture delegates loopback DNS, including the six-argument native call, to the real resolver. The original 29 cases and 22 direct consumers pass. A too-narrow initial DNS correction failed and was discarded; the final 50-case replay and four Oracle contract cases pass. |
| Explicit application package inventory | Stale inventory reproduces in pristine `03123a00f`; first-failing commits untraced. | Exact inventories now include the existing performance modules and the extracted catalog participant module. The unchanged package-boundary assertions pass; no directory or line limit was relaxed. |
| Runtime-loading import architecture guard | Pristine `03123a00f` and `bf78d0b1a` report the same 95 references. All are internal storage composition: 87 fixed storage-prefix imports and eight inspections of already-loaded classes. | The guard admits only a statically fixed absolute storage prefix inside storage adapters. Unknown, relative, foreign and rebound targets remain rejected. Class inspection uses already-loaded modules without importing code. Both complete architecture modules pass, 44/44; all five native compositions load. Evidence: `/private/tmp/brane-import-guard-XMdXBm/`. |
| Query audit command receipt | Three command tests fail on verified pristine `03123a00f` with the absent `_read_boundary` import, present in `dd129000a` by source history. | The shared command now uses the existing fixed snapshot and retains the native observation token through receipt validation and cleanup. Canonical transitions, long-prefix fallback, restored history, unowned writes and lost acknowledgements remain tested. Real-plugin query success and committed revocation pass on all five engines. |
| SQLite query availability evidence | The complete query-admission module reproduces eight failures/errors on pristine `03123a00f`, including rejection of the read-only `data_version` pragma. First-failing commit remains untraced. | The runtime authorizer permits that exact read; pragma assignments and unsafe pragmas remain denied. Real commits invalidate availability evidence. The complete 24-case admission module and eight clock tests pass. |
| Query admission test hooks and native fixture selection | Four stale owner hooks reproduce on pristine `03123a00f`. MySQL/Oracle query setup separately fails before query execution because its fixture never captures selected revision/history; native first-failure origins remain untraced. SQL Server's disposable client also lacked the real plugin's required NumPy/USearch dependencies. | Hooks now reach the current closed reader and actual settlement transaction, with reached-call assertions and unchanged denial/recovery expectations. Selected native fixtures use the existing validated selection helper and close their owners. The SQL Server client receives the plugin's existing pinned dependencies only in its disposable container. Initial failures and corrected native passes remain separate; no repository dependency or product fallback was added. |
| OAuth rejection and custody-closure receipts | The two real reflection regressions reproduce in pristine `3c06ca103`; trace reaches the unregistered append at admitted-writer exit. This is the same mechanism introduced by `4d5731a84`; this additional path was not independently bisected. | Scoped append commands repaired in all five adapters. Complete SQLite OAuth execution passes 12/12; rejection stays durable after custody closure, and unknown provider outcomes remain unknown. Two receipt/rollback contracts pass on every engine. |
| MySQL tool-invocation relation readback | Combined read present in `dd129000a` by source history, not first-failure bisection. The native fixture selects the relation key but returns null relation fields; direct and reduced-join reads find the row. | Explicitly bounded one-row relation CTE repairs the query without another call or weakened decoding. Both native receipt tests now pass; the same shared query is exercised on all five engines. |
| OAuth resource-custody fixture | Four missing-storage errors reproduced from pristine `3c06ca103`; origin untraced | Parent creation commits before a fresh fixture session is opened; runtime commands and final readback consume that explicit session. All four previously failing SQLite custody cases pass. |
| Policy-capture and authority-checkpoint test pins | Requested policy was only in memory after the fixture's canonical-initialization conversion (`72dc9ff951`, source history). Three policy tests and the old OAuth checkpoint count reproduce as failures/errors in pristine `3c06ca103`. | Persist the requested policy before Run capture. All three model-policy cases pass, including 42 admitted rounds and rejection of the 43rd. OAuth asserts one selected-source renewal per reached checkpoint and both execution/settlement modes, rather than an obsolete count of 12. Real revocation/expiry tests remain. |
| ADR policy-composition text pins | ADR-175 consolidation `d0bd6faa8` by source history; 28 failed subtest assertions reproduced in pristine `3c06ca103` | Equivalent current Accepted wording replaces obsolete literal fragments; all 24 architecture tests pass. No ADR, invariant or approval boundary is changed. |
| Terminal/index test migration | Six terminal errors and the index-hook error reproduced from pristine `5eecccc86`; first-failing commits not bisected | Replaced removed transaction/readback hooks with reached current writer hooks. All nine terminal and nine event-inventory cases pass. Provisional readback failure asserts rollback and lower-level unavailability; lost commit acknowledgement asserts unknown with completed durable state. No product outcome was changed to satisfy these tests. |
| Launch-failure readback test | Incorrect postcommit expectation reproduced from pristine `5eecccc86`; origin untraced | The reached provisional-read fault now proves rollback: unchanged Job/Run/delegation, no closure event and lower-level unavailability. All three launch-failure tests pass. Product classification is unchanged. |
| HTTP/prefix test migration | Nine errors reproduced from pristine `5eecccc86`. The HTTP resource argument is present in `dd129000a`; the old SQLite prefix module was removed in `47622419e` (source history, not a bisect) | HTTP fixtures now retain and close their required resource owner: nine live-inspection tests pass. The two prefix tests exercise the current selected consumer, including full 257-Move validation behind a one-row requested page and rejection of first-page corruption. |
| Computer dispatch / operation approvals | Basic success passes `d2992a4d9`, fails `4d5731a84`; verified | Scoped event, graph, operation and approval writers repaired; complete SQLite Computer class 7/7 passing, including restored reached fault injections. Basic dispatch and approval consumption also pass on all four native engines. |
| Artifact custody | `4d5731a84` changes 15 passes/2 errors to 4 passes/13 errors; verified | All 17 cases now pass. The two dynamic-model cases use a real accepted contextual turn, profile, consent and model initialization; no pending-input bypass remains. Reached provider-entry hooks prove late disclosure loss or ownership corruption withholds previously approved bytes. Native artifact custody remains unverified by this slice. |
| Cancellation storage ownership | Actual-worker cancellation passes `592c83eb4`, fails `8379c03f9`; verified | Canceller-owned selector now performs both profile observations. Complete SQLite class 9/9 passing; actual-worker cancellation also passes on all four native engines. This does not close the separate late-return race below. |
| Skills / launch | New provenance-writer failure in `4d5731a84`; the skills launch was already red at its parent | Scoped provenance writes repaired. Skill delivery now supports a verified empty Move prefix. Actual skills launch, content-free provenance and real revocation before first delivery pass. The stale borrow-count assertion now checks acquisition release and callback lifetime instead; the operation-budget tests are unchanged. |
| Participant lifetimes | Current failures reproduced; individual origins untraced | Complete SQLite class 20/20 passing. Positive fixtures use the scoped write command; rejection of arbitrary participant writes remains tested. Known committed cleanup failure retains its distinct exception. |
| Shared Move prefix | Current failures reproduced; individual origins untraced | Complete module 10/10 passing. Fixtures consume the production scoped ledger and relation command; receipt and cleanup failure coverage remains. |
| Sequential model storage unit module | Current failures reproduced; individual origins untraced | Fixture now consumes the same scoped brane command as production. Four cases pass, including rejection of a retired relation writer. |
| Memory runtime observations / Recall cancellation | Source-only behavior `d2992a4d9`; cancellation owner `8379c03f9`; late handoff `f8bc333f0` by source history | Recall cancellation-publication passes on SQLite. Late-return completion and revocation repaired with four dedicated real-worker cases, including reaping before normal close. The obsolete observation hook now measures actual connection leases: every provider entry has zero active leases, and all observed leases retire. This behavioral check passes on all five engines. |
| Web search / image generation delivery | `_delivery_facts` uses role=None at frame delivery since `72dc9ff95`, by source history | Reached real-grant revocation exposed a second defect: delivery was withheld but the known denial reason was dropped, leaving the Run RUNNING. The host now retains the denial through known failure closure; completed Move evidence is preserved. Both delivery-window regressions pass; native results are recorded below. |
| Web search writer/receipt fault injections | Receipt validation moved into its writer in `592c83eb4`, by source history; all four stale methods reproduced in pristine `e3214f528` | Repaired: custom ledger callbacks run in their actual intent/terminal writers, a mismatched provisional receipt rolls back before dispatch, and lost acknowledgements are injected at the current RunStorage writer exit. The complete SQLite Web search class passes 24/24. The separate committed-cleanup test remains. |
| Direct host fixture (`storage/test_host.SQLiteHostTests`) | All 13 setup errors reproduced in pristine `e3214f528`; first-failing commit remains untraced | Repaired: the fixture closes ordinary storage before acquiring a phase, carries real conversation Context, and uses the current callback constructor. All 13 cases pass, including committed/lost acknowledgements and foreign-participant rejection. The separate public-launch callback-delivery class passes 9/9. |
| Rejected tool proposal receipts | Restoring the host fixture at `b61ac0823` exposed an unregistered fixed writer; exact first-failing commit untraced | Repaired in all five adapters: only the validated rejection append/readback fragment registers its writes. SQLite refusal and receipt classes pass; four behavioral cases pass on every native engine, including unrelated-write and caught-fragment-failure rejection. |
| Invocation journal fixture | Stale ordinary-session construction reproduced in the repair candidate; first-failing commit untraced | Repaired to consume RunStorage and inject failures at its current command/readback boundaries. Complete module passes 22/22. |
| Callback lock-order module | All three failing methods reproduced in pristine `e3214f528`; first-failing commits remain untraced | Repaired: four methods pass. A real competing writer proves progress before native read/write/readback acquisition while the callback gate is held. The obsolete helper-name enumeration is replaced by that behavioral check; current Context selection and delivery/cancellation lock-order checks remain. |
| Published embedding route | Reader `_connection` removal present in `dd129000a`; earlier introduction inside checkpoint untraced | Complete module passes 13/13 after repairing three stale methods. Tests verify shared logical ownership, released leases, warm physical reuse, fresh historical/stage validation, database replacement/changeback and permanent owner fencing after failed rollback. |
| Model terminal receipt | In-transaction validation change `7c78993fb`, by source history | Repaired stale assertion and strengthened rollback proof: failed provisional receipt leaves the Move RUNNING with no terminal event, trace or relation; one attempted model call is never replayed. Lost acknowledgement remains a distinct committed-but-unacknowledged case. Complete selected SQLite model class passes 23/23. |
| Embedding invocation events | Two contention subtests never reach trace hook; introducing commit untraced | Complete module passes 17/17. The optional-trace hook now accepts the current explicit session/scope parameters; both IMMEDIATE and EXCLUSIVE contention injections are reached, return within the unchanged 0.5-second bound, preserve successful vectors and cause no provider replay. |
| Native consume after admission revocation | Guard bypass `8a2c0f336`; before/after tests commit real model and Context grant revocations | Pristine `aa3ee1161` probes exposed zero handoffs/requests but an unknown turn and RUNNING Run; the older non-completion assertion missed classification. The current repair retains the exact explicit pre-release refusal, closes the known failure as `binding_or_authority_changed`, and preserves it through reapproval. Guard exceptions, post-release failures and uncertain cleanup remain unknown. See the native-handoff and cancellation verification below. |
| Known denial / rollback classified unknown | Terminal mismatch tests in `77017a2c5`; some broad catches predate performance work | Known model-grant denial now retains its fatal reason through acknowledged settlement and failure closure, including after reapproval. Classification review complete: the terminal writer reports proven rollback as unavailable; the aggregate turn stays unknown while its Run lacks committed closure. Five receipt-corruption cases assert both levels, with two representative cases passing on every native engine. Host acknowledged-prefix loss and unavailable durable readback still withhold unsupported results; the complete host/delivery classes pass 22/22. No new closure, replay or failure reason was invented. |
| Model Move limit tests | `_relations` removal in `dd129000a`; fixed 16-block limit removed by the approved context cutover in `305c0dd10`; source history | Repaired: scoped relation reader exercises exact model lineage, and ordered flat input follows the current contract. Both formerly failing cases and the complete module pass. |
| Terminal-storage unit module | Separate readback/candidate methods removed in `f8bc333f0`; source history | Repaired: fault injections reach the actual single-writer receipt boundary; rollback, forged-input and lost-acknowledgement checks remain. All four formerly failing methods and the complete module pass. |
| Intermittent native fixture preparation | Observed in the known-denial candidate; introducing commit untraced | SQL Server's first case once found zero mounted Computer resources during setup, before exercising revocation; its isolated rerun passes. Oracle's first case once took 205 seconds, exhausting the batch deadline during the fourth case; the missing case passes separately. Causes remain unproved; failures and diagnostics are retained, with no timeout increase. |
| Canonical batched relations | `320537016` duplicates relation endpoint/event policy in the adapter | Repaired: ordinary and batch creation share the kernel service's pure endpoint/event preparation function. The adapter retains bulk reads, projection statements and rollback. All six relation contract cases pass on all five engines. |
| ADR-175 length | Current uninterrupted crossing `39322cfb9`, 399→408 lines; verified; review found 523 | Consolidated to 398 lines. Duplicated chronology was removed, unique clauses were moved into the decision, and repeated prose was shortened. Accepted meaning, precedence, companion count and the original below-400 limit are unchanged. |
| ADR-159 length | `72dc9ff951`, 449→455 lines; source history verified | Consolidated amendment metadata to 449 lines, below the unchanged 450-line limit. Its governing decisions and companion are unchanged; all 117 selected ADR/composition checks pass. |
| Repository structural-policy expiry | Existing exceptions have `review_on: 2026-11-01`; introducing commit untraced | The registered policy refuses to run after expiry. No exception was renewed. All 36 affected directory scopes pass the stricter default policy with no exceptions; this does not qualify the whole repository. |
| Managed completion / turn admission / private deletion | First-failing commit untraced; two representative failures reproduced in the pristine reviewed HEAD archive, with all 8,345 tracked blobs reverified afterwards | Ordinary SQLite namespace admission replaced the existing phase authorizer, losing its transaction observation. Admission now preserves that owner's guard. All 30 SQLite cases across the three classes pass. Native managed/deletion coverage was not run in this repair. |
| Memory pair identity mutation | Sealed metadata implementation present in `d2992a4d9`; earlier introduction untraced | Repaired stale test: the actual coordinator consumes its captured required-participant classification despite mutation of either the original DTO or a detached materialization. Equal foreign tokens, replaced participant tuples and revoked custody remain rejected. No provider is invoked. |
| Standard Agent Context | Graph composition omission `320537016`; prelaunch lineage change present in `dd129000a`; invalid Memory affinity fields present in `9694eb04d`; late storage binding omitted after `8379c03f9`. Source history only, not an exhaustive first-failing-commit bisect. | Repaired four product composition defects exposed after correcting the selected-storage fixture. Ordinary submission uses the session's canonical graph commands; prelaunch captures its required lineage; Memory affinity follows the actual lifecycle/owner/pair; the ready Recall owner binds the executing RunStorage before intent. All five Standard Agent tests and three Basic Agent tests pass on SQLite. Full native Standard Agent workflows remain unrun. |
| SQLite connection-cleanup warnings | Reproduced on the repair candidate; first-failing commit untraced | Traced to two abandoned fixture owners. Corpus seeding now borrows its runtime provider; sequential setup closes the preliminary runtime before replacement. The original reproduction closes all 32 owners, and nine seal/dispatch plus 25 callback/storage/cleanup checks pass without ResourceWarnings. This resolves the reproduced fixture leak, not every possible repository leak. |
| Native Windows locking | Prior evidence; no Windows runtime used in this repair | Native Windows behavior remains unverified; no platform qualification is claimed. |
| Memory writer fence assertion | `7bef7377b`, verified source diff | The 0→1 change counts selected writer entry after the fence wait, not plugin execution. Current owner authorization occurs there. Fresh normal grant revocation still causes no plugin callback, no retained item and releases the fence. The complete three-case writer-fence module passes. |
| Skills storage architecture pin | `RunSkillResources` constructor now consumes an injected provenance callback; origin untraced | Updated the structural check to require that callback and forbid a separate provider. Existing recorder storage/history requirements and no-adapter-import checks remain. |
| Turn graph/binding fixture drift | Reproduced from a pristine `4916c3346` archive; introducing commits untraced | Graph metering expected two event-ID queries despite deduplication, and its progress instrumentation escaped the runtime lease. Binding used the retired Context v1 key and unnormalized selection event, an absent connection hook and obsolete object-read hooks. Fixtures now use the current Context writer and content reader, assert fault hooks are reached, and close selected owners. The complete SQLite graph and binding classes pass 19/19. No product guard was relaxed. |
| Legacy function-tool turn inspection | Two failures reproduce on pristine `4916c3346`; introducing commits untraced | The synthetic worker fixture lacked the canonical bound turn required by production model authority. The three cases now use public conversation intake, worker execution and publication. Actual unclosed dispatch remains unknown; denied network entry records no effect and permits known completion. Restart, HTTP, CLI, receipt cursors and all four corrupt-copy rejections pass. No production guard or outcome expectation changed. |
| Debugging-history fixture | Dependent synthetic-turn helper was replaced with the public lifecycle above. Its separate missing HTTP `resources` argument also reproduces on pristine `4916c3346`; introducing commit untraced. | Real public model and MCP turns now supply history; the active ordinary-Run fixture retains and closes its explicit resource owner. All seven cases pass, including profile isolation, snapshot consistency and bounded history. |
| Late cancellation loser classification | Pristine `aa3ee1161`, Fable's supplied real-owner probe; earlier ordinary `already_terminal` test did not reach classification failure | Repaired in the completion coordinator: its acknowledged terminal CAS survives an uncertain losing attempt. The attempt itself still reports unknown. Committed cancellation and unacknowledged terminal commit retain their existing behavior; reached adversarial coverage verifies both. |
| Complete SQLite Memory class | Pristine `aa3ee1161`: 99 tests, 95 passes and four failures in 540.07 seconds; embedding-hook changes present in `5db8ece60` and in-session pair reads in `3c06ca103` by source history, not first-failure bisection | The four assertions/hooks are repaired without relaxing denial, lineage or effect-count checks. The complete class passes 103/103 in 590.42 seconds on the final repair candidate, including four added regressions. The prior focused cases did not establish whole-class success; this run does. |
| Invocation-history reuse | Pristine `aa3ee1161`: 20 tests, 15 passes, three failures and two errors; introducing commits untraced | Repaired. All 21 cases pass. Corrupt-history fixtures bypass append projection only while injecting damage; a separate test proves normal malformed/duplicate appends are rejected. Removed the already-disabled SQLite replay cache instead of extending it to the joined receipt query. Fresh snapshots, one combined receipt query, lineage index use and dependency rejection remain asserted. |
| Receipt pages | Pristine `aa3ee1161`: 12 SQLite tests, nine passes, one failure and two errors; introducing commits untraced | Repaired. All 12 SQLite receipt cases and seven selected inspection cases pass. The CLI fixture now owns close(); corruption and acknowledgement-loss hooks reach the current paths. Two reads of one unacknowledged dispatch are acknowledgement and failure classification; the actual tool handler is never called, including during later inspection. |
| Artifact callback cleanup | Pristine `aa3ee1161`: three tests, two failures and one error; introducing commit untraced | Repaired. All four cases pass. The fixture uses the scoped canonical writer. Missing provisional receipt proves rollback and quarantine; lost postcommit acknowledgement proves durable completion with quarantine and no replay. Cancellation and disclosure-revocation checks remain. |
| Web Memory coordinator | Pristine `aa3ee1161`: seven tests, four passes, two failures and one error with real loopback fixtures; introducing commits untraced | Repaired. Seven Web Memory and seven HTTP-control cases pass. The public fixture now installs and selects its required Context provider. The prior failure was ContextBudgetError before tool approval, not a presenter-timing defect. Activity checks validate the four real Context events as well as status, reasoning and output. |
| Personal-turn storage | Pristine `aa3ee1161`: 30 SQLite tests, 28 passes and two errors; introducing commits untraced | Repaired. All 30 SQLite cases pass. The closed-cursor check expects the owning lease error; foreign-participant injection verifies both immediate rejection and poisoned-lease cleanup failure, followed by a clean new lease. |
| Selected notification completion | Pristine `aa3ee1161`: all three fail; introducing commit untraced | Repaired. All three cases pass with canonical Context/conversation preparation shared with public launch. This fixture repair is separated from the graph-projection performance slice. |
| Public bound preparation | Pristine `aa3ee1161`: 12 tests, 11 passes and one error; introducing commit untraced | Repaired. All 12 cases pass. The vault hook targets the current invocation membrane; Recall/model/Observe and vault-lifetime assertions remain. |
| Live challenge owner expiry | Pristine `aa3ee1161`: 11 tests, nine passes, one failure and one error; introducing commits untraced | Repaired fixture; all 11 cases pass. Direct Computer preparation and durable reads receive the selected storage provider. A deterministic two-owner case reproduces the positional-timer failure, then passes when selecting the exact owner timer. The combined 64-case run also passes; the original intermittent run had no timer attribution, so its precise cause is not claimed proven. |
| Terminal prefix-count classification | `4916c3346` introduces the common terminal fact loader, by source history; controlled real-row corruption reproduced on pristine `aa3ee1161` | Repaired in the shared loader: a typed durable-structure error restores structural_invalid without changing scope errors. Three contract cases pass on every engine (SQL Server: two original passes plus the corrected corruption fixture). Corrupt prefix keeps the Run unclosed, blocks Observe and publication, and does not replay the model. |
| Delegated allowance publication | Both inherited history cases fail at admitted-writer exit in verified pristine `aa3ee1161`; same mechanism as `4d5731a84`, without an independent first-failure bisection | The five adapters now register the complete allowance writer, with no provider callback inside it. A pure comparison rejects a foreign claim history. All five seven-case contracts pass; Oracle and SQL Server each have six original passes plus the corrected foreign-reader fixture. Typed/history fixtures use canonical conversation and Context preparation. |
| Runtime loading guard and SQLite prefix helper | Directory-wide exemption introduced by `b6e81ac54`; direct chunk-helper coverage missing after the selected-reader migration | Removed the unused runtime-directory exemption and added an injected-import regression. Added real SQLite 257-row traversal, early corruption and missing-tail checks for the original helper. The 52-case architecture/prefix group passes. |

### Follow-up adjudication of `aa3ee1161`

Evidence: `/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-review-followup-1f1h7dmo/`.
The baseline is a Git archive, verified against all 8,354 tracked blobs before
and after execution, with no differences. Each runner records exact selectors
and reports no foreign project source modules; the
pending graph implementation is not part of this baseline. No product or test
source was changed for this review. Temporary probes strengthen outcome checks
and preserve their failures rather than changing repository expectations.

- **Late cancellation, corrected after the supplied probe:** the ordinary
  `already_terminal` loser passed, but that did not cover failure during the
  loser's later classification. Fable supplied `/private/tmp/fable-probes/late_cancel_probe.py`;
  pristine `aa3ee1161` reproduces `already_terminal` followed by `outcome_unknown`,
  an unpublished answer and a completed Run. The earlier non-reproduction is
  withdrawn for this schedule. The coordinator must retain its acknowledged
  terminal CAS while draining the losing attempt; missing terminal acknowledgement
  or committed revocation custody still prohibits this promotion. Regression
  repair and verification are recorded below.
- **Operation ratchet:** a permanently red ratchet cannot detect the next
  regression reliably. `3c06ca103` lowered its ceiling to 29 while its recorded
  guarded action still measured 31. After the correctness repairs, establish a
  dated, passing regression baseline from the complete measured action, retaining
  the separate 19-operation target and unresolved operation justifications.
  Resetting a regression baseline does not approve 31 as the architectural goal.
  No test ceiling is changed by this review.
- **Prefix coverage:** `3c06ca103` replaced direct tests of the retained SQLite
  chunk helper with tests of the current selected reader. Those new tests cover
  a 257-Move prefix, but do not cover the old helper still used by test-support
  readers. Restore its bounded/corruption coverage or explicitly retire it after
  migrating its remaining consumers.
- **OAuth checkpoint assertion:** `[1] * len(checks)` verifies one source renewal
  per reached checkpoint; `set(modes) == {False, True}` prevents a vacuous zero-call
  pass. It no longer asserts twelve boundaries. Keep reached credential-release,
  dispatch and settlement tests; a fixed obsolete boundary count is not an
  authority invariant or a useful performance target.
- **Runtime import guard:** `b6e81ac54` also fixes a three-part slice compared with
  a four-part allowed prefix. This activates the whole existing runtime-directory
  exemption, in addition to admitting fixed data-layer imports. No current
  flagged imports were found in that runtime directory, but future imports there
  are exempt from this guard. Earlier descriptions mentioning only adapter
  composition were incomplete; this boundary needs explicit coverage.
- **ADR provenance:** the October 24 owner-approval label already exists in
  `5603d6281`, is removed in `dd129000a`, then restored in `d0bd6faa8`; it was not
  invented during the latest consolidation. The November 3 aggregate-terminal
  amendment was folded into clarification metadata. Its `Amended 2026-11-03`
  identity is now restored without changing the decision. The SQLite namespace repair is in `50be02343`, not
  `c7c40e2c0`; the current inventory now names that exact repair coordinate here.

Known-denial classification and the unresolved composed Web failures take
precedence over further statement reductions. Broader manual retesting may
discover more issues, but this review is not a clean bug-pass handoff.

The scoped-write audit found 16 direct application event appends: three in Run
writers, eight receiving caller-owned transactions and five owning ordinary
transactions. The first eleven now use the existing scoped event command; the
five ordinary owners were not blindly changed. Resource ownership, Computer
operation/approval projections and artifact approval commands also required
explicit registration of their fixed writes. These adapter corrections are
implemented consistently in SQLite, PostgreSQL, MySQL, Oracle and SQL Server.
They do not acknowledge arbitrary callback writes or relax phase identity checks.

Repair evidence is in `/private/tmp/brane-writer-repair-qurz4vyx/`. Each JSON
summary lists exact test selectors and loaded-source provenance. The attempted
`affected-modules` run had an invalid selector and was interrupted; it is not
acceptance evidence. `affected-modules-final` is the corrected initial invocation,
before the subsequent fixture and managed-namespace corrections.

`candidate-manifest.json` records the frozen Python source hashes used for the
native checks. Each engine's `test-result.json` records four passing cases:
actual Computer dispatch, one-time approval consumption, actual worker
cancellation, and rejection of mismatched currentness facts or an unexpected
Move before first delivery. PostgreSQL took 55.52 seconds, MySQL 107.91 seconds,
Oracle 138.78 seconds and SQL Server 149.41 seconds inside their test runners.
These are correctness-run durations, not application latency measurements.
All four uniquely owned disposable fixtures were removed. Native artifact
custody/approval and managed-session workflows were not covered by those four
cases and are not claimed verified.

The final affected-module invocation is recorded exactly in
`checkpoint-command.json`; its summary, per-test records and full output are
`checkpoint-modules.json`, `.jsonl` and `.log`. Focused intermediate results
remain available, including the two real-owner delivery revocation tests and
the 19-case SQLite artifact-approval module. The earlier uncommitted Recall
acquisition reduction remains separate and is not accepted as a performance
checkpoint by this repair. No new operation count or latency gain is claimed.

The final module run completed in 207.77 seconds: **133 passes, two errors and
30 explicitly skipped native cases**, with no foreign project modules loaded.
Both errors are the dynamic-model artifact cases listed above. The complete
SQLite launch (37), participant-lifetime (20), shared-prefix (10), cancellation
(9), Computer (7), and managed/private-session (30 plus one local deletion outcome) groups pass; so do the four
sequential-model-storage unit cases and 15 artifact-custody cases. The native
four-case runs are separate from those skips, not evidence that every skipped
case passed. Ruff and `git diff --check` pass. The strict affected-directory
structure report is `checkpoint-structure-strict.json`; the rejected registered
policy attempt is retained as `checkpoint-structure.json`.

### Native handoff correction

Evidence: `/private/tmp/brane-native-handoff-buq9ctfq/`, based on
`50be023436b212ae4c5b68c691ad25687ae7d181` plus the preserved Recall change.
The new tests first failed against the uncorrected guard: both real grant
revocations still allowed native request handoff. After restoring the existing
operation guard, the callback-authority and native-preparation unit modules plus
four SQLite revocation scenarios pass **39/39**. Both post-admission revocations
and the unchanged successful Memory workflow pass **3/3 on each native engine**;
all owned disposable fixtures were removed. The native source hashes, exact
commands, source-root checks and per-test results are retained in that directory.

The same fixture now measures **31 acquisitions / 31 snapshots / 31 operations,
674 executes and 12 batches**, with zero unattributed acquisitions and seven
unbudgeted operations. Restored handoff authority accounts for two snapshots and
six executes. The previous best remains **29 / 668** in the pending Recall
checkpoint: the regression ratchet fails and the 19-operation target stays red.
No budget was raised. The obsolete assertion that native consumption opens no
storage is replaced by an assertion that its current-authority cost is visible
and attributed; behavioral revocation tests enforce the actual authority rule.
These counts are not an accepted performance checkpoint or a latency claim.

The independent `late_cancel_probe.py` uses the real worker, live cancellation
control and cancellation owner, delaying only result publication. Its preserved
JSON shows `unavailable` cancellation, `outcome_unknown` turn, `running` Run,
one model call and no published answer. No cancellation request was durably
accepted, so normal terminalization should have continued. The repair below
addresses this case; the probe does not establish every terminal-versus-revocation
race or justify converting genuinely uncertain effects to success.

### Late cancellation completion

Evidence: `/private/tmp/brane-late-cancellation-slal2sa9/`, based on
`cfc080617` plus the separately preserved Recall work. The normal terminal writer
now decides from durable cancellation and delegation facts even when a local
attempt is pending. A settled no-effect loser preserves the normal result. When
the writer has already observed a durable cancellation request, the original
Run owner can finish it after external attempt admission closes. This uses the
existing cancellation CAS and handoff; it does not reopen callbacks, restart a
worker, replay a provider call or relabel an uncertain effect as success.

The first candidate passed three late-return scenarios, but a separate adversarial
probe found cancellation could reap the worker before normal close. That ordering
lacks a clean-exit proof even though termination and revocation are known. The
fourth regression first failed and then passed after selecting the existing known
termination proof. No clean proof is fabricated. The stale-revision test's first
fixture mistakenly supplied revision 1, which was still current; its corrected
version reads the real revision and supplies a different one. Both initial and
corrected failure evidence are retained rather than combined into a pass claim.

`final-command.json` records the exact focused invocation: **51/51 pass**, including
all four late-return cases, the full SQLite cancellation class, owner-thread and
late-admission unit cases, the Recall publication race and ADR checks. No foreign
project modules were loaded. The same Memory capture remains **31 operations,
31 acquisitions, 31 snapshots, 674 executes and 12 batches**, with zero
unattributed and seven unbudgeted operations. The unchanged **29/668** ratchet
still fails; **19** remains the target. This is a correctness repair, not an
accepted performance checkpoint or a latency claim.

The final candidate's native checks and source hashes are under `final-native/`:
**4/4 pass on each engine**. PostgreSQL took 62.16 seconds, MySQL 146.58 seconds,
Oracle 188.34 seconds and SQL Server 197.84 seconds inside their test runners;
these are verification durations, not operation latency. The tested source
hashes were rechecked unchanged, and all owned disposable containers were removed.
The first copied MySQL/Oracle launchers had an incorrect temporary script path;
those attempts did not run tests and their disposable fixtures were removed.
Their corrected invocations retain separate logs. No timeout limit was raised.

Ruff, `git diff --check` and the strict default structure check of all five
affected source-directory scopes pass. The broader runtime/tool ADR modules run
43 cases with one failure: ADR-159 has 455 lines against its below-450 invariant.
The same failure occurs in a pristine `cfc080617` archive, with all 8,345 tracked
blobs verified afterwards and no foreign project modules loaded. It remains in
the single repair inventory above; this baseline comparison does not excuse it.

### Canonical relation policy ownership

Evidence: `/private/tmp/brane-relation-policy-lkke44fp/`, based on `60a10d52d`
plus the separate pending Recall work. Ordinary relation creation and the fixed
batch command now use `prepare_relation_creation_events` in the existing kernel
brane service module. It decides which observed endpoints satisfy the relation
and constructs the canonical identity/event envelope. The adapter no longer
reimplements those rules; it reads distinct endpoints in bulk and persists the
ordered event/projection set under its existing atomic command. This implements
ADR-175's existing ownership decision without adding a storage port or changing
plugin authority.

The existing kernel/SQLite checks pass **22/22**, and the new mixed-target case
passes separately. The final six-case relation contract passes on every engine:
ordering, duplicates, adjacency, declared bounds, invalid scope/endpoint/value,
partial-write rollback, input-callback write rejection and mixed target semantics
are covered by those cases and their subtests. Native runner durations were
PostgreSQL 11.88 seconds, MySQL 102.01 seconds, Oracle 126.40 seconds and SQL Server
138.55 seconds. `commands.json`, `source-manifest.json`, each engine's results
and `verified-summary.json` preserve the selectors and unchanged source hashes.
All disposable fixtures were removed; no timeout was raised.

The same Memory capture completes at **31 acquisitions / 31 snapshots /
31 operations, 674 executes and 12 batches**, with zero unattributed and seven
unbudgeted operations. The **29/668** ratchet and **19-operation** target remain
red. Ruff, diff whitespace and strict structure checks for the three affected
source-directory scopes pass. These are focused correctness checks, not release
qualification or a latency improvement claim.

### Known model-authority denial

Evidence: `/private/tmp/brane-known-revocation-eh3l8v3c/`, based on `e5f4fde22`
plus the separately preserved Recall work. The real grant-revocation case already
returned `DENIED` at terminal currentness; the defect was losing its fatal reason
and requesting `model_inference_failed`, whose fence required `READY`. The model
owner now preserves an observed grant denial after acknowledged failed-Move
settlement, and the coordinator requests `binding_or_authority_changed`.
The original terminal writer may close that known failure under current denied
or ready facts: a later reapproval cannot erase the earlier fatal attempt.
This clarifies ADR-123's existing first-fatal-failure rule, not success authority.

The challenge probe caught an overbroad initial mapping: unavailable admission
observations also became `authority_denied`. The final mapping admits only the
existing missing/revoked or mismatched-grant reasons; other admission errors keep
`unavailable`. Two additional regressions cover claim and preparation reads.
Provider/commit uncertainty and an unavailable terminal observation still prevent
closure. No effect is replayed, and no extra database operation was introduced.

The final focused invocation is `final-focused-command.json`: **76/76 pass**,
covering all portable Context write-ownership cases, the complete model-Move
module and storage ADR checks. The three actual-worker cases distinguish real
revocation, real reapproval after failed settlement and an unavailable terminal
read; each asserts the Run/Job states, exact failed prefix, no model call and no
Context publication. The two read-classification cases also pass independently
after formatting. The former write-ownership module's two existing contracts
were split into a sibling test package; the recorded AST comparison confirms no
test was removed. All seven affected source-directory scopes pass strict default
structure checks, Ruff passes, and no structural exception was renewed.

The earlier broad invocation ran 117 tests: per-test records show 111 passes and
six failing methods (three failure and four error records, including a subtest).
Both affected modules reproduce those exact failures in a pristine `e5f4fde22`
archive: all 8,345 tracked blobs match after testing, with no foreign project
modules loaded. Their owners and source-history origins are in the single repair
inventory above; they are not treated as acceptable baseline failures.

The same final Memory capture completes at **31 acquisitions / 31 snapshots /
31 operations, 674 executes and 12 batches**, with zero unattributed and seven
unbudgeted operations. The **29/668** ratchet fails and **19** remains the target.
This is focused R&D correctness evidence, not performance acceptance or release
qualification.

Native evidence is split explicitly. `native/` records four passes per engine
before narrowing the unavailable-error mapping. For the final source,
`final-native/` records four passes on PostgreSQL and MySQL, three passes plus a
setup failure on SQL Server, and three completed passes before Oracle's unchanged
300-second deadline interrupted the fourth case. SQL Server's failed setup had
zero mounted Computer resources and never reached its revocation check.
Oracle's first case eventually passed after 205 seconds; a process sample showed
driver round trips and one database wait snapshot reported no blocking session.
Neither observation establishes the root cause of the slowdown.

`completion-native/` reruns only those two missed cases: both pass (Oracle 45.87
seconds; SQL Server 48.68 seconds). Thus all four behaviors have passing final-
source results on each engine, but the original failed/timed-out invocations are
not relabeled as clean runs. The SQL Server diagnostic rerun did not reproduce
the empty catalogue. Source hashes match across these runs, no foreign project
modules were loaded, and every owned disposable fixture was removed. These are
test durations, not application latency measurements.

### Stale model and terminal test boundaries

Evidence: `/private/tmp/brane-owner-test-repair-2q3h8uqo/`, based on `8ef1f4c9a`
with the same separate Recall work. Both complete modules pass **18/18** after
test-only corrections; the pristine-before evidence remains in the known-denial
directory. No product behavior or architecture changed. Model lineage inspection
uses the phase's relation port. The approved 2026-10-25 model-package cutover
removed the fixed 16-input limit; its replacement case verifies all 17 flat blocks
retain order and v1 selection lineage without persisting their private text.

Terminal tests now exercise the production command directly instead of patching
removed candidate methods. The success case asserts one retired writer. The
receipt-failure injection is reached after native writes but before commit and
asserts rollback of Job, Run, delegation and event; the result is unavailable,
not success. Separate lost-commit-acknowledgement coverage still preserves the
committed result as unknown. Custom backing callbacks and a substituted
delegation remain rejected before a write fragment. Ruff, diff whitespace and
strict structure checks pass for both affected test directories.


### Native result-delivery correction

R&D evidence: `/private/tmp/brane-native-delivery-7lexshvc/`. At the actual
worker callback transport, each new native delivery test first proves that the
Move and capability terminal event committed, then revokes the exact grant
through `ScopedPermissionGrantService` before entering the delivery window.
Both hooks execute, the provider runs once, and no result is enqueued. Before
the correction, both Runs remained RUNNING. After it, the known denial closes
the Run as FAILED with its completed Move intact; image bytes and artifacts
remain unpublished.

The host retains the first known callback/delivery reason and passes it to the
existing terminal owner. This is the existing ADR-123 first-fatal rule, clarified
in the decision, register and exact companion; it does not create a new authority
owner. No SQL or adapter bypass was added. A failed observation is not recast as
a grant revocation. Explicit transaction uncertainty or unconfirmed committed
cleanup still withholds aggregate closure and permits no provider replay. The
adversarial uncertainty checks first reproduced two misclassifications, then
passed after those exception classes were retained separately. All seven focused
native/model/skills delivery cases pass.

The first broader invocation ran 97 tests: its summary records 14 failures and
15 errors, including subtest records, so those numbers are not method counts.
The four Web search methods were repaired and their complete class rerun passes
24/24. The image class (10), public-launch delivery class (9), cancellation class
(9), and storage ADR module (28) all pass. The 13 direct-host fixture methods and
three lock-order methods remain open in the inventory above; no green claim is
made for those modules. Their failures and the four earlier Web search failures
were independently reproduced in a pristine archive of `e3214f528`, with all
8,347 tracked blobs checked again after testing and no foreign project modules
loaded. Exact commands, full logs and source checks are retained in the evidence
directory. The structural subtests and fixture failures must be repaired, not
removed or treated as evidence of conformance.

The same Memory census completes at **31 acquisitions / 31 snapshots /
31 operations, 674 executes and 12 batches**, with zero unattributed and seven
unbudgeted operations. Its unchanged 29-operation/668-execute ratchets remain
red, and the target remains 19. The separate pending Recall change is still
uncommitted. This correction claims no acquisition or latency improvement.

The final native candidate passes both real-grant delivery revocations and the
two positive Web search/image publication workflows: **4/4 on PostgreSQL,
4/4 on MySQL, 4/4 on Oracle and 4/4 on SQL Server**, with no skips or foreign
project modules. SQLite passes the same behaviors in the complete classes
above. `native/commands.json`, per-engine `test-result.json`, logs and the frozen
6,649-file Python manifest identify the exact candidate. All source hashes were
unchanged after the runs, and the final container inventory confirms that every
owned disposable fixture was removed. These four cases per native engine do not
qualify the remaining open modules. Ruff, `git diff --check` and the strict
structure checker pass for all four affected directory scopes; no expired
structural-policy exception or test budget was renewed.


### Rejection-writer and host/journal repair

Evidence: `/private/tmp/brane-host-journal-repair-s511tlr5/`, starting at
`b61ac0823`. Restoring the direct host fixture exposed a product defect:
`tool_rejections.append` wrote a validated canonical refusal but did not register
its fixed writes with the admitted transaction. The phase therefore rolled back
a legitimate refusal. SQLite, PostgreSQL, MySQL, Oracle and SQL Server now use
the existing repository-write fragment around only the append, savepoint and
exact receipt check. Parent, source and approval validation remain outside that
fragment. No additional query, new abstraction or authority exemption was added.
The new adversarial cases prove that a prior unrelated write cannot be accepted
by this fragment and a caught fragment failure cannot commit its receipt.

The journal fixture now constructs its actual RunStorage owner. The host fixture
releases ordinary session custody before phase acquisition and includes the
selected conversation Context and worker history handle. Lost acknowledgement
injections now run after actual commit/receipt boundaries. Freeze retains existing
acknowledgements without a database acquisition; fresh canonical comparison is
exercised separately at the actual lifecycle readback boundary. These are explicit
test-boundary corrections, not relaxed outcome assertions. A deliberately corrupt
reservation fixture bypasses only its append-time projection validator and proves
the rejection reader still rejects the canonical reservation regardless of source.

`host-journal-final.json` records **68/68 passes**: direct host 13, callback
delivery 9, rejection receipts 20, invocation journal 22 and callback lock order 4.
`worker-fixture.json` records two additional real-worker currentness checks, both
passing. Every result records its selectors and has no foreign project modules.
`native/commands.json` identifies four cases per native engine: denied tool,
malformed proposal, unrelated-write rejection and caught-fragment rollback.
All **16/16 native cases pass**, with no skips. The 6,649 Python source hashes
match before/after those runs, and all four uniquely owned fixtures were removed.
These focused results do not qualify every native host or journal test.

The same Memory census remains **31 acquisitions / snapshots / operations,
674 executes, 12 batches, zero unattributed and seven unbudgeted operations**.
The helper initially treated the capture's `(report, diagnostic)` return as a
report; that post-capture error is preserved in `memory.log`. The saved capture
was then unpacked and validated without repeating or replacing the measurement.
The census passes and the **29 / 668 regression ratchet still fails**; the
19-operation target and all budgets are unchanged. This repair claims no
performance improvement. Ruff, diff whitespace and eight affected directory
checks pass under the strict default structure policy.


### Artifact and embedding fixture restoration

Evidence remains under `/private/tmp/brane-host-journal-repair-s511tlr5/`, after
`40fe7ce54`; these are test-only corrections. `artifact-model-before` reproduces
both missing-turn errors. `artifact-final` passes the complete **17-case** custody
module after using the existing selected-profile/turn admission path. Both late
revocation hooks are asserted reached and only the first provider request occurs.
The ownership-loss case deliberately corrupts its disposable ownership projection;
it is not claimed to exercise an operator deletion workflow.

`embedding-published-before` records three removed-connection-field errors.
`embedding-published-complete` passes **13/13** after probing the selected
physical owner and current logical borrows. Warm historical resealing opens no
new physical connection, but still reads bounded canonical provenance each time.
Read failures return no proof; corrupt history/staged bytes and owner substitution
remain rejected. Restoring the original database inode cannot revive an owner
that observed replacement. A separately reached rollback failure closes its
native handle, fences further acquisition and reports cleanup uncertainty even
at shutdown. The fixture explicitly expects that shutdown error and verifies no
physical resources remain; it does not clear the owner's failure latch.

`embedding-trace-before` records both unreached contention subtests: the mock
rejected new keyword arguments before entering its body. `embedding-events-final`
passes the complete **17-case** module with the actual trace signature. Provider
completion and canonical embedding events survive optional-trace contention;
no trace is persisted and no provider call repeats. All three final summaries
record exact selectors and no foreign project modules. Ruff, whitespace and
both affected directory checks pass. No product code, architecture decision,
performance budget or native adapter changed in this fixture-only checkpoint.

## Sequential conversation and Memory composition repair — 2026-11-04

R&D evidence: `/private/tmp/brane-memory-authority-repair-1gse44m5/`.
The original Standard Agent fixture overrode selected storage with a bare provider,
so it failed before exercising ordinary submission. Restoring the selected fixture
exposed four real product defects in sequence; none was fixed by bypassing a guard:

- Ordinary submission supplied `BraneRegistryService` to the batch graph consumer.
  It now uses the existing `storage.brane_commands` port, as other conversation
  writers already do. There is no second kernel batch implementation.
- Prelaunch omitted the required `SequentialRunLineage` argument. Its owner now
  captures that lineage and passes it to the existing durable currentness check.
- Host Memory affinity read nonexistent callback fields. It now validates the
  exact callback lifecycle, fact owner, revalidator and retained pair against
  currentness; the lifecycle already binds the worker and session. Unit cases
  reject substituted pairs, fact owners and revalidators.
- Sequential Recall was constructed before execution storage existed, then given
  a phase without having its owner bound. The executing coordinator binds its exact
  selected provider/history and RunStorage while Recall is still ready. Rebinding
  to another owner or binding after retirement is rejected; binding opens no lease.

The sealed Memory metadata test now exercises the real coordination consumer.
Changing a caller DTO cannot make a required lane optional; changing a detached
copy cannot modify later reads. Exact token identity and revocation checks remain.
The obsolete runtime-observation hook is replaced with actual native lease tracking
at real provider entry. The check asserts that leases and calls were observed,
that no lease crosses provider entry, and that all observed leases retire.

`context-modules.json` records **8/8 SQLite tests**: the full Standard and Basic
Agent Context modules, including actual Computer effects, compaction, restored
progress, uncertain Context publication/lineage, and incomplete-summary rejection.
`owner-modules.json` records **53/53** host-session/execution, prelaunch, Memory
currentness and callback-storage tests; the subsequently added local binding case
passes in `late-storage-binding.json`. `memory-current-boundaries.json` retains
an intermediate test-edit error and the passing SQLite lease check; subsequent
results supersede the metadata-test error, not the saved failure evidence.

Two cases pass separately on **each** native engine: real Memory provider-entry
lease release and caught partial graph projection rollback in ordinary/admitted
writers. Exact selectors and timings are in `native/*/test-result.json`.
All 6,649 frozen Python hashes were unchanged after the runs, and all four owned
fixtures were removed. These checks do not establish full native Standard Agent
coverage. Test durations are not application latency measurements.

Ruff, diff whitespace and the strict default structural check pass for all nine
affected directories (`structure.json`). This checkpoint does not accept the five
pending Recall performance files, raise any ratchet, or claim the 19-operation goal.
The last unchanged Memory measurement remains 31 operations, 674 executes and
12 batches against ratchets of 29/668/12. Terminal receipt/classification and ADR
consolidation work remain open; this is not manual-retest or release qualification.


## Receipt classifications, ADR consolidation and fixture cleanup — 2026-11-04

Evidence: `/private/tmp/brane-receipt-classification-mn5tg1sb/`.
This completes the confirmed regression repair inventory above, with the explicitly
unrun platform/integration checks still listed. It does not complete the SQL goal.

The remaining receipt classifications follow ADR-123's existing companion:
failed T2 validation cannot undo an attempted external effect or authorize replay;
known aggregate-terminal rollback returns unavailable without inventing closure;
commit/readback uncertainty remains unknown. A model response received in memory
is not a committed model Move. Similarly, a proven aborted terminal transaction is
not a completed Run. Tests now distinguish those facts instead of asserting only
the final turn label. No permission, cancellation or public state-machine rule was
changed to make the tests pass. The already-repaired known-denial path remains a
known failure when its exact terminal closure commits.

Verification in this checkpoint:

- `model-module.json`: 23 selected SQLite model cases pass, including real invocation,
  failed provisional receipt, absent rolled-back event/trace/relation and no replay.
- `terminal-and-host.json`: 27 cases pass: five malformed terminal/prefix cases and
  both complete host/delivery classes. Corruption cases observe the real terminal
  decision as unavailable and the unclosed aggregate turn as unknown.
- `native/*/test-result.json`: two terminal-corruption cases pass on each of
  PostgreSQL, MySQL, Oracle and SQL Server. The 6,649-file Python manifest matched
  immediately after those runs; later changes were confined to architecture-test
  expression and the separately verified fixture cleanup. All owned containers
  were removed. Full native product suites and Windows were not run.
- `writer-fences.json`: all three cases pass, including actual grant revocation
  while blocked on the generation fence. The historical 0→1 assertion is explicitly
  retained because the writer now owns that check; the provider callback stays at zero.
- `adr-final.json`: 117 selected architecture/ADR tests pass. ADR-175 is 398 lines;
  ADR-159 is 449. The register records editorial consolidation, with no new decision,
  companion, precedence change, relaxed limit or inferred approval label.
- `dispatch-cleanup-before.full.log` preserves the warning reproduction. Owner
  tracing identified the preliminary fixture runtime and independently selected seed
  provider. Seeding now shares the existing provider; replacement closes the old
  runtime. `trace-owner-cleanup-before.json` and `trace-owner-cleanup-after.json`
  distinguish two unclosed owners from zero. `dispatch-cleanup-after.json` records
  nine passes; `fixture-consumers.json` records 25 passes. Both complete logs contain
  no ResourceWarnings. A regression asserts actual selected transports were opened
  and every owner is closed with no retained transports afterwards.

The unchanged complete Memory census succeeds with **31 logical database operations,
31 acquisitions/cuts, 674 Python executes and 12 batches**, zero unattributed work
and seven unbudgeted acquisitions. Five of seven assertions pass; the fixed 29/668/12
ratchet and 19-operation target both still fail (`memory-budget.json`). Neither was
raised, skipped or reclassified. Fixture work is excluded. These counts describe the
composed test turn, not every Shell refresh, and are not latency measurements.

At that repair checkpoint, the five Recall performance files remained separate.
They were subsequently verified and included in `3c06ca103`; the consolidated
performance assessment and manual retest plan are now linked at the top of this
record. Focused R&D success supports manual retesting; it does not establish release qualification,
full native Standard Agent/artifact/managed-flow coverage, native Windows locking,
or whole-repository structural compliance. The expired structural exceptions were
not renewed; all six directories touched by this final repair pass satisfy the
strict default checker without exceptions.


### Turn-reader consolidation checkpoint — 2026-11-04

The ordinary function-tool turn reader now acquires its projection, attachments,
canonical lifecycle/graph and initial challenge together on all five adapters.
Native snapshot/participant guards, history policy and attachment relation checks
remain with their existing owners. No permission result is retained between
operations. The identical complete Memory action measures 31 operations,
622 executes and 12 batches; the statement ceiling is lowered, while the
operation ratchet and target remain red.

Verification: the final complete SQLite graph/binding classes pass 19/19;
all 11 SQLite public-publication cases pass; the two architecture modules pass
44/44. Three focused native cases per engine pass on PostgreSQL, MySQL, Oracle
and SQL Server: combined fact acquisition, corruption rejection, and actual
public publication/launch. The additional missing-projection corruption runs on
SQLite, Oracle and SQL Server; PostgreSQL/MySQL retain their earlier three
corruption subcases for this checkpoint. No full native suite is claimed.

At this checkpoint, the pristine archive and candidate both exposed two legacy
inspection failures, repaired in the follow-up below. The archive reproduces the old graph and binding
fixture failures before their corrections. Initial sandbox listener refusals
and a temporary MySQL runner path error are preserved separately from product
results. All task-owned disposable containers were removed; no timeout was tuned.
Exact commands, source hashes, limits and results:
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-function-turn-kpj2tsjs/verification.json`.

### Inspection fixture closure — 2026-11-04

The final inspection repair uses the existing public conversation → worker →
MCP → publication workflow. It removes the manual terminal-turn synthesis around
an unrelated Run. An unsettled actual dispatch still produces `outcome_unknown`;
a reached network-policy denial makes zero remote calls, records a known
unsuccessful attempt and allows the following model response to complete.
Corruption tests open the copied database through its own provider, retaining
duplicate, foreign-actor and mismatched-Run rejection.

The dependent debugging-history fixture now uses the same public lifecycle.
Its missing HTTP resource-owner argument was separately reproduced from the
pristine archive and repaired with explicit cleanup. Both complete modules pass:
`.venv/bin/python -m unittest -v tests.integration.agents.function_tool_approval.inspection.test_turn_inspection tests.integration.agents.debugging.test_history`
— **10 tests, 38.254 seconds, no failures or errors**.

No production source, budget or authority policy changed in this follow-up.
The 31-operation/622-execute/12-batch Memory census therefore retains its original
measurement provenance; neither native scenarios nor performance were rerun for
these test-only changes. Whole-repository and release qualification remain unrun.
Exact baseline/final commands, source hashes and limits are recorded in
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-function-turn-kpj2tsjs/inspection-verification.json`.

### Native handoff and late cancellation repair — 2026-11-04

Fable's two supplied probes both reproduce on pristine `aa3ee1161`. The late
cancellation probe reaches the real owner returning `already_terminal`, then
injects a failure in the loser's classification; this is the failure window the
previous passing test missed. Its unknown result hid a completed Run's answer.
The native handoff probe commits a normal grant revocation, prevents all request
release and provider traffic, but incorrectly leaves the turn unknown.

The completion coordinator now drains the losing attempt without erasing its
own acknowledged terminal CAS. The cancellation attempt still reports unknown;
this is not a retry or an inferred cancellation success. Missing terminal commit
acknowledgement and committed revocation custody retain the withholding path.
The new race tests execute the real cancellation owner and cover completion,
cancellation winning first, and terminal commit acknowledgement loss.

Native request custody now retains an explicit authority refusal before releasing
the exact prepared request. The original owner closes the known failed Move, Run,
Job and turn with `binding_or_authority_changed`; reapproval cannot erase that
attempt. Guard exceptions, non-Boolean decisions, provider errors after request
release and uncertain cleanup remain unknown. No SQL, additional observation or
permission cache was introduced by either repair. Plugin authority and request
release checks remain in their existing owners.

The four stale Memory methods now observe the current pair-read and embedding
claim boundaries. The dependency-change test uses normal `replace_plugin_settings`
and verifies the actual embedding fixture receives no new request. Known
post-response revocation expects failed closure while retaining its lineage checks.

Verification evidence is under
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-native-denial-repair-u7ktil9q/`.
`candidate-source.json` records the full working tree, including the paused graph
batch. A separate pristine archive plus only the ten correctness source/test files
passes all ten focused cases; its manifest has no unexpected differences and no
pending graph code. Each test runner records exact selectors and rejects foreign
project modules. These are R&D results, not release qualification.

| Check | Result |
| --- | --- |
| Whole SQLite Memory class | 102/102 pass, 597.33 s |
| Whole SQLite model class | 23/23 pass, 60.09 s |
| Isolated correctness cases | 10/10 pass, 67.65 s |
| PostgreSQL focused contract | 6/6 pass, 78.37 s |
| MySQL focused contract | 6/6 pass, 184.98 s |
| Oracle focused contract | 6/6 pass, 265.10 s |
| SQL Server focused contract | 6/6 pass, 272.91 s |
| Native request/context unit checks | 32/32 pass |
| Host coordination and architecture modules | 117/117 pass |

The whole Memory class passes; no new performance checkpoint is claimed.
The 29-operation regression ceiling remains unchanged in this correctness slice.
After the remaining repairs, replace that permanently red ceiling with a dated,
measured passing baseline while preserving the separate 19-operation target.
Web Memory, prefix-corruption classification and the other open inventory rows
still prevent an all-clear for manual retesting.

## 2026-11-05: Remaining review repairs and delegated allowance publication

The follow-up inventory above now distinguishes repaired product behavior from
migrated fixtures. Prefix-count contradictions use a typed adapter error that
restores `structural_invalid`; transaction-scope failures keep their own meaning.
The additional delegated-tool reproduction found another unregistered writer:
allowance publication rolled back before the first model request. All five
adapters now acknowledge that complete command through the existing repository
write boundary. Claim history must equal the Run storage history. No new storage
abstraction, authority cache, provider bypass or transaction across an effect was added.

The SQLite invocation replay cache was already ineligible and incompatible with
the joined receipt reader. It is removed. Tests now prove one coherent receipt
query per independent read, index use and rejection of changed dependencies.
Malformed/duplicate append rejection is tested separately from injected corrupt
history. The runtime-import guard no longer exempts an entire directory, and the
original SQLite prefix helper has real 257-row, corruption and missing-tail coverage.

Evidence: `/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/brane-web-prefix-repair-s6386zx_/`.
The pristine baseline's 8,354 Git blobs were reverified with no differences.
JSON reports record exact selectors and reject foreign source imports. Native
fixture failures are retained separately: SQL Server corruption must use its
owned executor, and Oracle/SQL Server permit a foreign readonly participant,
not a second nested writer. No timeout was increased.

| Focused R&D check | Result |
| --- | --- |
| Combined artifact, Web Memory, personal storage, public preparation and expiry | 64/64 pass |
| Invocation history, receipt pages, inspection and SQLite prefix corruption | 41/41 pass |
| Final delegation/history group | 30/30 pass |
| Typed tools, delegated history and lost publication acknowledgement | 7/7 pass |
| Exact-owner expiry, including a separate live owner | Whole module 11/11 pass |
| Public/delegated Context fixtures and notification completion | 11/11 pass |
| Architecture and both prefix readers | 52/52 pass |
| Ordinary native-admission unit checks | 9/9 pass |
| Whole SQLite Memory class | 103/103 pass, 590.42 s |
| Delegated allowance contract | All seven cases pass on each of five engines |

The whole Memory run and fresh capture include the separately tracked graph
projection candidate. Its complete capture is 31 operations, 617 executes and
six batches, with fixture activity excluded. The dated ratchet replaces 29 with
31; the independent 19-operation acceptance gate remains open. This closes the
listed repair inventory, not whole-product or release qualification.
