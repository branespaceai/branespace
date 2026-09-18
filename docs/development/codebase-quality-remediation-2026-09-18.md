# Codebase quality remediation — 2026-09-18

R&D implementation record for the owner-authorized follow-up to
[the audit](codebase-quality-audit-2026-09-18.md). This is not architecture
authority, release qualification, or a claim that all repository debt is gone.

The first-pass record below is retained as history. The continuation section
records the subsequent debt reductions and current verification results.

## Behavior and verification repairs

- Restored explicit Python test-inventory assignments without changing the live
  exclusion or reducing regression coverage. Inventory checks now run separately
  from the structural-debt assertion, and validate the actual inventory instead
  of duplicating its frozen counts/hashes in another file.
- Repaired SQL architecture detection using syntax and bounded provenance for
  the existing non-database worker. Real database imports, SQL and unproven
  execution receivers remain detected. Reviewed missing application catalog
  entries against their existing ownership.
- Model failure identity now includes owner-admitted operation semantics and
  binding facts. Query/document embedding, different model profiles and changed
  runtime bindings cannot clear one another's failures. Generic and unclassified
  failures remain invocation-specific. Version-one episode history is retained;
  new narrow successes do not rewrite or resolve it. Unknown outcomes and
  revision fences are preserved.
- Startup now observes retained remote MCP dispatches without canonical
  settlement. The store validates bounded indexed pages; publication rechecks
  under the write transaction. Partial reconciliation withholds status. Startup
  neither dispatches nor settles the tool, and status/history reads remain
  read-only.
- The disposable recovery rehearsal exposed a further real-data defect: both
  canonical relevance-source readers return `(corpus_revision, event_sequence)`,
  but the recovery fence compared that pair with an integer revision. Recovery
  now extracts and validates the corpus revision. Two tests reproduced the
  failure without mocking that reader; successful promotion resolves the exact
  episode, while a later canonical write invalidates the proof.
- Added a separate Shell CI job for the committed dependency lock, typechecking
  and all interaction tests, with Node 24.16.0 and npm 11.13.0. Its setup action is
  pinned to the verified [v6.4.0 commit](https://github.com/actions/setup-node/commit/48b55a011bda9f5d6aeb4c2d9c7362e8dae4041e).
  No artifact is published and the job does not depend on the Python job.
- Repaired stale Shell tests against actual current behavior: shared semantic
  styles, grouped CSS selectors/repeated media queries, the profile-only
  composer, particle loader, saved Run defaults, renderer readiness and browser
  disconnection copy. Timing, permission-call and semantic-color assertions
  remain. The closed command-surface assertion moved from the oversized
  bootstrap suite to the existing session-bridge suite that owns that contract.

## Ownership repairs

Memory now derives immutable grant expectations in one place for cold and
retained paths. Exact plan/participant validation, ordering, persistence
admission, fresh grant reads, and snapshot custody/currentness remain unchanged.

Agent Session history materialization receives explicit caller-owned brane,
relation and object stores. The caller retains authority, candidate acquisition,
transaction ownership and event publication. The package is organized into
contracts, context, lifecycle, runtime and projections; its public package
exports remain available.

Agentic now gives artifact content and presentation their own view-local
lifetime. The existing typed reader supplies content; cache limits, coalescing,
timeouts, cancellation, URL release, PDF work, stale-result fences and modal
focus remain coordinated. Profile selection and turn authority stay in the
workspace. The former flat directory is a five-directory hub with at most 13
entries in any leaf.

Spatial now owns disposable media admission/decoding separately from renderer
and layout state. Eligibility, ranking, exact-target freshness and canonical
read authority stay with their prior owners. Its four responsibility leaves
have at most 15 entries. Agentic and Spatial caches remain separate because
their lifetimes and release rules differ.

Installed views have one lifecycle owner for catalog reads, exact-release
consent, mount identity, suspension and disposal. Tab focus/order, URL state and
durable Session mutation stay in the workspace. Six related files now live in
`host/pluginViews`; delayed mounts cannot revive closed or replaced views.

Sequential HTTP admission and release now share one specific, typed, slotted
state owner, including a single lock. The concrete lane and its direct bases
remain; its MRO gains the state owner before `object`. The three existing
preflight ceilings use one constant of 16. Admission/release logic and seal
identity remain unchanged; 60 `attr-defined` suppressions were removed. A
measured cancellation-test race was corrected by preparing its database before
starting its ten-second worker, without increasing that timeout.

## Structural policy and remaining debt

The existing checker now measures every Git-owned directory entry, including
non-Python files, dotfiles and implicit child directories, against the skill's
15-entry rule. Python convention files count toward width and only excuse
mixing. Old Python-package budgets retain their old meaning and do not silently
waive these broader checks. The measurement reuses existing tooling; no new
dependency, policy exclusion or blanket grandfathering was introduced.

Strict checking remains red for legacy width/mixing, stale exception budgets
and oversized files. Root metadata and other potentially legitimate layout
conventions remain visible for exact policy review. The new check must not be
described as repository-wide conformance. Existing migration bytes and public
contract identities were not reorganized to satisfy counters.

The ledger retains **131 entries**. Moved paths were remapped and seven existing
ceilings were lowered; none were raised and no exception was added by this
remediation. The original dirty feature's approved entries are preserved.

| Affected owner | Before | After | Remaining limit |
| --- | ---: | ---: | --- |
| Session lifecycle commands | 3,507 lines | 3,159 lines | Still oversized; bounded history is now a 418-line owner. |
| Agentic workspace module | 5,664 lines | 4,756 lines | Still oversized; artifact content/presentation has explicit lifetime owners. |
| Spatial workspace module | 4,308 lines | 3,674 lines | Still oversized; media admission/decoding is separate. |
| Shell workspace | 3,187 lines | 2,918 lines | Still oversized; installed-view lifecycle is separate. |
| Directories over 15 entries | 66 | 63 | Session, Agentic and Spatial now have cohesive hubs/leaves. |
| Mixed directories, excluding Python convention modules | 14 | 14 | Includes unclassified metadata/layout conventions. |
| Sources over 1,000 physical lines | 103 | 103 | No claim of repository-wide compliance. |

The final native check reports 159 findings across 575 owned directories:
63 strict width, 14 strict shape, 37 stale-ledger, 16 legacy package-width,
three legacy package-shape and 26 source-limit findings. Findings can overlap
on a path. The new strict checks add previously invisible findings, so this
total is not directly comparable to the audit's 92-error legacy report.

Further cohesive work is still required in the large controllers and
interaction suites, the 187-entry sequential directory, and the broad Shell
host/bridge directories. Session import relocation also expanded an already
oversized server composition file from 1,458 to 1,472 physical lines; its
ceiling was not increased. Structural green status requires additional
remediation and exact review of legitimate conventions, not another budget
refresh. The conservative status-unavailable marker and wider relevance-owner
coupling noted in the audit also remain follow-up work.

## Verification record

Focused checks already completed:

| Scope | Evidence |
| --- | --- |
| SQL/import/catalog fixes | 26 architecture tests passed. |
| Strict directory checker | 20 synthetic guard tests passed; real repository check correctly reports remaining debt. |
| Model failure scope | 13 fallback tests, six existing model regressions and three capability regressions passed. |
| MCP restart | Nine restart cases and nine status cases passed across two focused runs. Indexed query plan checked; no full-history scan/sort in the examined plan. |
| Relevance recovery | Two real-source cases failed before the tuple fix; all 13 relevance cases passed afterward in 21.221 seconds. |
| Memory | Five derivation/revocation cases and three authority/custody checks passed. |
| Session ownership | Five limit/layout/dependency checks, eight lifecycle/history cases, 50 completion/activity/presenter cases and three real function-tool-context cases passed. Relocation and extraction were also compared at AST level. |
| Sequential lane | 23 idempotency/admission/release/settlement cases passed in 190.240 seconds; cold imports, concrete bases, slots and single-lock assertions passed. |
| Original Shell baseline | 1,734 passed and 14 failed; one failure was sandbox-denied loopback listening, separately rerun successfully. The remaining stale tests were corrected before relying on them for extraction evidence. |
| Shell baseline repairs | 114 bootstrap/workspace/system tests passed; 30 CSS-contract tests and eight related interaction cases passed. |
| Command-surface ownership | 37 bridge/bootstrap tests passed after moving the unchanged closed allowlist assertion. |
| Agentic extraction | 346 relocated Agentic/theme/bootstrap cases passed; final artifact package passed 39 cases. |
| Spatial extraction | 189 cases passed across all 13 Spatial test files, including three focused media-owner cases. |
| Installed views | 60 lifecycle/controller/workspace cases passed, including nine new lifecycle regressions. |
| Shell architecture checks | 35 invocation/control/reference tests passed; unauthorized transport/permission fixtures remain rejected. |
| Final combined Shell | All 1,779 tests across 128 files passed in 37.73 seconds; TypeScript checking passed. The isolated Vite proxy test needed permitted loopback listening. |
| Final Python inventory | 9,976 tests across 1,077 modules; manifest validation and three inventory-policy tests passed. Categories, live exclusion and support assignments were preserved. |
| Final architecture regression | All 71 import, detector, guard, application-layout and HTTP-hygiene tests passed in 37.165 seconds. This tests the checks and boundaries, not global structural compliance. |
| Final Python style | Ruff and formatting checks passed for all 117 Python files changed or introduced since the audit snapshot. |
| CI configuration | YAML parsed; Shell job independence checked; existing unqualified-artifact workflow test passed. Hosted Actions have not been executed. |
| Final scope | Diff/whitespace and report-link checks passed. All 216 inventoried migration, plugin-contract, ADR and selected root/dependency configuration files remained byte-identical to the audit baseline. |

These overlapping runs are listed by purpose and must not be summed as a count
of distinct tests. No exhaustive Python regression, release
qualification, dependent-repository repin or canonical artifact generation was
used as a debugging loop. Running user services and the testing home were not
operated on.

Source-path changes need a Core restart and browser refresh for testing. This
pass does not restart the user's processes or migrate their active home.

### Disposable integrated rehearsal

A fresh home on owned ports 18774/15173 exercised production operational status
components, HTTP operational and Session routes, command-authority verification,
mounted fixture-plugin currentness and canonical SQLite event/projection stores.
Two actual domain-record creation commands supplied revision `(2, 17)`; the
canonical revision helper was not patched.

- A controlled maintenance failure appeared as **Alternate · 1** in the browser.
  Three status/history reads left the event count at 20 and worker dispatches
  at zero. Continue closed the status dialog.
- Both an HTTP-created and a browser-created chat completed while Alternate
  remained active, with durable output and canonical Run/Move records.
- After loading the correction, clicking the production **Retry indexing**
  control showed pending, then completion and **Normal**. The exact generation
  was promoted with two deterministic worker requests (apply/finalize).
- Another backend restart on the same home retained identical three-event
  failure history and both full chat projections, including output and Run/Move
  identities. Event count stayed **89 → 89** and new worker dispatches stayed
  **zero**. Browser refresh retained Normal without a repeated notification.

The created browser tab and only owned fixture servers were closed; neither
test port retained a listener. The model, indexing worker, grants, route planner
and source-facet metadata used explicit deterministic fixtures. This does not
verify real-provider indexing content, full Shell launcher/bootstrap,
Agentic/Spatial browser presentation, plugin disabling or full navigation.
Those limits remain separate from the passing Shell interaction suite.

Temporary harness and diagnostics are at
`/var/folders/wk/6xxrr_7n3d9523zqxkz9trdr0000gn/T/branespace-operational-remediation.b1f59hqt`.
The meaningful outcomes and limits are retained here because temporary output
is not durable release evidence.

### Challenge review

Focused independent reviews and coordinating source inspection examined
scope equivalence, old failure history, uncertain dispatches, transaction
fences, authority freshness, exact lane identity, late callbacks and cleanup.
AST comparisons checked moved logic rather than assuming that passing mocks
proved equivalence. This caught the artifact context-cancellation lifetime and
the real canonical revision mismatch; both were corrected and verified. No
further material regression was found in the reviewed slices. Whole-product
correctness and zero regression risk are not established by these checks.

### Reproducible final commands

Run from the repository root:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run test:interaction -- --maxWorkers=2
.venv/bin/python -B tools/test_tiers.py validate
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_architecture_guard \
  tests.architecture.application.test_service_and_cli_layout_boundaries \
  tests.architecture.http.test_surface_hygiene -q
.venv/bin/python -B -m unittest \
  tests.integration.operational_failures.test_relevance -v
.venv/bin/python -B -m unittest \
  tests.integration.agents.runs.test_sequential_http_challenge_idempotency_gates \
  tests.integration.agents.runs.test_sequential_response_construction_http_lane \
  tests.integration.agents.runs.test_sequential_response_construction_http_challenge_release_custody \
  tests.integration.agents.runs.test_sequential_response_construction_http_terminal_settlement -v
.venv/bin/python -B tools/architecture_guard.py --check
git diff --check
```

All listed product/fixture checks passed. The native structural command is
expected to fail on the remaining debt described above. Final temporary logs
use `/tmp/branespace-quality-final-*`,
`/tmp/branespace-remediation-final-*` and
`/tmp/branespace-final-recovery-tier-*`; these are disposable R&D diagnostics,
not canonical release evidence.


## Continuation: remaining structural debt

This owner-authorized continuation stays in R&D. Its baseline is the completed
first pass above: 103 oversized sources, 63 overfull directories, 14 mixed
directories, and 131 exception entries. Earlier uncommitted feature and audit
work was preserved. This is a decomposition of existing owners, not a new
kernel abstraction or an architecture decision.

### Completed ownership changes

| Owner | Continuation baseline | Current source size |
| --- | ---: | ---: |
| Session lifecycle commands | 3,159 lines | 761 lines |
| Agentic workspace module | 4,756 lines | 675 lines |
| Agentic rendering module | 1,765 lines | Removed; presentation resides with profiles, Sessions, semantic items and feedback. |
| Shell workspace | 2,918 lines | 980 lines; largest extracted owner is 827 lines. |
| Spatial workspace module | 3,674 lines | 684 lines |
| Agentic bridge client | 1,536 lines | 780 lines |
| Session bridge client | 1,112 lines | 586 lines |
| Onboarding bridge client | 1,171 lines | 526 lines |
| Plugin System bridge client | 1,102 lines | 76 lines; response projections remain in their own owners. |

Session commands retain the public service interface while delegating explicit
operations to lifecycle, context and projection owners. Transaction boundaries,
claim/currentness checks, cancellation, deletion ordering and uncertain outcomes
are preserved. No service bag, inheritance layer or new kernel service was
introduced.

Agentic now composes view-local owners for session reads and activity, profile
selection, turn submission, artifact actions, semantic publication and request
lifetimes. Extracted presentation functions live beside the corresponding
state owner. A reproduced late artifact import after composer disposal now
releases its preview allocation without publishing stale UI; the durable import
is not retried. All Agentic production TypeScript files are below 1,000 lines.

The Shell workspace separates durable Session mutation, navigation, corpus
observation and presentation from its composition entry. Deferred callbacks keep
the original initialization and disposal order. Formatting remains conventional
and readable rather than compressing statements to meet the line limit.

Spatial separates neighborhood reads/pagination, perspective and reader layout,
card construction, renderer projections and validation from view composition.
New tests exercise stale reads, late renderer resolution, disposal and context
loss. Rendering algorithms and host-mediated record authority are unchanged.

The bridge's 91 formerly flat modules now occupy 15 responsibility groups, with
function-tool subgroups for profiles, authority and execution. Pure response
projection code was extracted from four oversized clients. Network dispatch,
retained attempts and authority remain in the existing clients; class identities
and public exports are preserved. There are no old-path forwarding modules.

Sequential's 186 implementation modules now form seven owner groups with 28
leaves: callbacks, memory, preparation, execution, inspection, HTTP and
construction. All 37 directories have at most 12 entries and no mixed layout.
The 44 public root exports are unchanged. Internal imports and test patch paths
were retargeted; worker protocol payloads remain canonical data, not serialized
Python module identities. Two existing dictionary-lookup lint findings were
corrected after verifying ordinary immutable-dictionary semantics.

The existing operational-status server composition now uses the same package
shape as its sibling features, preserving the public endpoint import. An
orphaned unit test moved to its existing agent-tool owner, and a historical Shell
memo moved under development documentation. Their contents are unchanged.

### Boundary checks and challenge review

The broader verification exposed previously stale architecture catalogs as
well as paths changed by this continuation. Repairs admit only the reviewed
current owners and exact terms or syntax. Prohibitions on SDKs, dynamic loading,
model defaults, direct model routes and transport authority remain executable.
The Spatial authority guard now covers the entire production subtree, with
negative fixtures in each extracted owner group. ShellRoot's harmless
`relevanceAuthorizations` property is no longer mistaken for an HTTP header;
actual header construction remains prohibited.

Independent reviews examined Session transaction and cancellation semantics,
workspace initialization/disposal and uncertain mutation handling, and Spatial
stale-result/renderer lifetimes. Agentic review caught and corrected spatial
wiring and the artifact cleanup race before the combined suite. No material
regression remained in the reviewed paths. Passing checks cannot establish zero
regression risk across the whole product.

Source comparisons included 392 sequential source snapshots with equivalent
logic/import bindings after path normalization, 22 moved Session operation
bodies, 19 Session delegate argument maps, 47 unchanged Agentic bridge
declarations, 157 other bridge declarations, 75 Agentic presentation declarations
and 42 Spatial helper bodies. Agentic's three deliberate lifecycle/composition
adaptations are separately recorded and tested. The subsequent two dictionary
lookup fixes are intentional and outside the pure-move comparison.

### Continuation verification

| Scope | Observed result |
| --- | --- |
| Complete Shell | 1,815 tests in 137 files passed in 39.19 seconds; TypeScript checking passed. Includes the disposable Vite proxy fixture. |
| Session lifecycle | 13 integration cases passed in 222.215 seconds; 53 unit/history/schema cases passed in 10.879 seconds. |
| Sequential execution | 36 execution/custody/release/worker cases passed in 331.429 seconds; two CLI/cross-process cases passed in 22.309 seconds; the dictionary-lookup correction passed its focused preparation case. |
| Workspace | 60 existing integration cases and eight observer/broker cases passed, including three new regressions. |
| Spatial | 193 cases in 15 files passed; independent review reran four lifecycle cases. |
| Agentic | 361 focused cases passed before the complete Shell run. |
| Root Shell/connection guards | 45 tests passed, including transport rejection in all extracted Spatial owners and SDK/loader rejection in the exact catalog runtime comparison owner. |
| Final combined boundary regression | 192 tests passed in 53.341 seconds across import/application, plugin/runtime, computer, inference, Shell, connection, domain-record and detector/structural-check scopes. |
| Python inventory | 9,982 tests across 1,077 modules validated; three inventory/partition/import-policy tests passed. Exactly six architecture test IDs were added; tier categories, live exclusion and support assignments were preserved. |
| Final Python style | Ruff and formatting checks passed for all 468 Python files changed or introduced since the continuation baseline. |
| Placement changes | 13 relocated profile-snapshot cases and three operational-status cases passed. |
| Protected scope | All 241 baseline files covering migrations, plugin contracts/catalog, ADRs and selected root/dependency configuration remained byte-identical. |

These runs overlap and are not a count of unique tests. Source moves require a
Core restart and browser refresh before testing the running development setup.
No user process or active testing home was restarted or changed by this work.

### Current structural result and next debt

| Measurement | Continuation baseline | Current |
| --- | ---: | ---: |
| Sources over 1,000 physical lines | 103 | 94 |
| Directories over 15 entries | 63 | 61 |
| Mixed directories | 14 | 10 |
| Recorded exception entries | 131 | 120 |

No newly oversized source file was introduced. Eleven exact exceptions were
retired and eight paths were remapped. No retained
ceiling, owner, reason or review date changed; no exception was added. The
sequential width exception and resolved source exceptions are gone. Retained
bridge exceptions that already had stale ceilings still report their debt.

The native checker remains red: 147 findings across 640 owned directories,
comprising 61 strict width, 10 strict shape, 34 stale-ledger, 16 legacy package
width, one legacy package shape and 25 source-limit findings. Findings overlap;
94 oversized files includes those with approved recorded exceptions. The
remaining failures were not converted into a passing result with exclusions.

Next cohesive work includes the broad Shell host directory, large interaction
suites, remaining renderer/record presentation owners, and the four oversized
sequential owners. The remaining metadata, migration, public-contract and ADR
layout questions need their own exact review; immutable bytes and public
identities must not be reorganized merely to satisfy a counter. The earlier
operational status-unavailable marker and relevance-owner coupling also remain
open. This continuation does not claim repository-wide structural compliance.

### Fresh disposable rehearsal after decomposition

A new disposable home on owned ports 18774/15173 repeated the production status
and HTTP Session workflow against the final product sources. Two canonical
record-create commands produced revision `(2, 17)`. Three initial status/history
reads preserved 20 events and zero indexing dispatches.

While the browser displayed Alternate with one failure, both an HTTP-created and
a browser-created chat completed with durable output and canonical Run/Move
identities. The production retry control showed pending, then completion and
Normal. Recovery promoted the exact owner with two worker requests and retained
the observed/request/result history. After a backend restart on the same home,
that history and both full chat projections were identical, the event count
remained 89, and worker/chat dispatch counts were zero. Browser refresh retained
Normal without a repeated recovery notification.

The browser tab and only the fixture's owned server processes were closed;
listener checks confirmed both ports were free. This used production status
components, HTTP endpoints and SQLite, with deterministic model, indexing,
grants and planning fixtures. Its small chat harness does not verify full
composed Agentic/Spatial UI, launcher/bootstrap, real-provider indexing, plugin
disabling or complete navigation. Those are explicit limits, separate from the
passing interaction suite.

Temporary harness and diagnostics:
`/private/tmp/branespace-spatial-final-rehearsal.l0t6izbn`.
No exhaustive Python suite, release qualification, repin, release artifact,
commit or push was performed.

### Reproducible continuation checks

Run from the repository root:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run test:interaction -- --maxWorkers=2
.venv/bin/python -B tools/test_tiers.py validate
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.application.test_service_and_cli_layout_boundaries \
  tests.architecture.plugins.test_runtime_activation_boundaries \
  tests.architecture.computer.test_mounted_and_direct_execution_architecture \
  tests.architecture.models.inference.test_provider_runtime_architecture \
  tests.architecture.models.inference.test_trusted_local_architecture \
  tests.architecture.shell.test_control_boundaries \
  tests.architecture.shell.test_invocation_boundaries \
  tests.architecture.shell.test_display_client_boundaries \
  tests.architecture.connections.test_connection_lifecycle_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs \
  tests.architecture.repository.test_architecture_guard \
  tests.architecture.repository.test_reference_guard_patterns -q
.venv/bin/python -B tools/architecture_guard.py --check
git diff --check
```

The native structural command intentionally still reports the remaining debt;
its failure is distinct from the passing 192 boundary/regression tests. Final
scope and whitespace checks passed. Continuation diagnostics and baseline maps
are under `/tmp/branespace-quality-next-1789690272`; Session and sequential
focused-command records are also under `/private/tmp/branespace-session-decomposition`
and `/tmp/branespace-sequential-regroup`. These are disposable R&D diagnostics,
not canonical qualification evidence.


## Further continuation: runtime, Shell owners and test isolation

This third owner-authorized pass remains R&D. Its frozen baseline is the previous
continuation above: 94 oversized sources, 61 overfull directories, 10 mixed
directories and 120 exception entries. Existing uncommitted work was preserved.

### Corrected a real execution defect

Two real coordinator scenarios failed before the structural edits: contributed
Memory Recall followed by model inference, and cancellation while the model
effect was in flight. Both providers completed, but the host failed before
recording terminal facts. Selective exception tracing showed the same cause:
`_validated_provider_response` required the original typed request, but
`SequentialModelMoveFacts` omitted that argument. The resulting `TypeError`
correctly left the operation uncertain rather than guessing a terminal result.

The three-line fix retains the already-constructed typed request and passes that
exact object to response validation. It does not rebuild the request, repeat the
provider, change authority, weaken validation or settle prior unknown attempts.
Both original system scenarios now pass with their original provider-call and
canonical completion/cancellation assertions. Four existing focused cases also
pass, covering actual success, known failure without retry, unknown effects
without guessed terminal facts or retry, and request-specific structured response
bounds and trace identity. The original failing disposable homes were retained
for evidence and not repaired or replayed.

### Completed decompositions

The browser-binding client now delegates strict wire-value/JSON/error validation
to one boundary-local owner; signing, key clearing, renewal and session custody
remain in the client. Stable command identity and operation-shape checks now have
a separate owner from authority renewal and managed-runtime reconciliation.
All 88 declarations preserve their original bodies. Exported error classes have
one definition and retain identity through the existing public imports.

Sequential host callback admission, frame delivery and uncertainty state now
have one concrete owner under the **same existing host lock**. The host retains
role-specific effects, content, lifecycle and cancellation coordination. Freeze
proof validation checks exact owner type, lock, Run, thread and predicate
identity. The FunctionTool proof branch is unchanged. Memory callback/observation
composition and sealed initial-plan construction also have distinct owners.
Native image-byte/effect custody moves as complete existing classes; dispatch,
Move facts and public class identities remain intact. All four previously
oversized sequential files now meet the source limit without compressed formatting.

The Shell host becomes an eight-directory hub with cohesive application, UI,
onboarding, permission, system, workspace, installed-view and operational owners.
Its largest leaf has 12 entries. All 119 host TypeScript files, including the
already-separated workspace owners, match the frozen bodies and ASTs after
normalizing only relative module paths. No forwarding files remain at old paths.

The 9,259-line Agentic interaction suite becomes 21 behavior suites, each at most
706 lines, with seven shared fixture modules. Every one of the 129 test call
bodies is byte-identical, 42 helper bodies preserve every syntax token, and all
171 expanded full test names remain. The split exposed a leaked
`IntersectionObserver` stub; relevant tests now install it explicitly and restore
globals afterward. Normal and shuffled file/test-order runs both pass, so suites
no longer depend on that accidental earlier test.

The Spatial renderer, conversation camera, particle field and domain-record
presentation host now each meet the source limit. Scene code is grouped by
renderer, conversation, semantics and geometry. Extracted owners hold concrete
card/event lifetimes, GPU resource disposal, exact camera arithmetic, particle
relations, reader placement, texture drawing and inert declared-field rendering.
Camera scheduling and authority remain with their existing owners. No generic
state container or forwarding barrel was introduced.

All 193 original Spatial cases remain, with one added GPU cleanup regression.
The split initially omitted two parameterized canvas-failure cases; the combined
count caught this, and their exact original block was restored. Comparison now
includes complete curried test expressions. All 194 cases pass at extraction
freeze. Independent review checked lifecycle, callback disposal, shared camera
references and first-error cleanup. A further 2,560 numerical comparisons match
exactly. These checks complement, rather than replace, the behavioral tests.

Shared Agentic and Spatial test fixtures use explicit `*.test.fixture.ts` names, preserving
the architecture guards' existing distinction between production and test code.
A new composition test parses TypeScript dependencies and rejects production
imports of test suites or fixtures, including static imports, re-exports,
literal dynamic imports and type-only imports. It uses the existing TypeScript
dependency and configuration; no production dependency or guard waiver was added.

Independent differential review also reproduced a pre-existing focus defect in
both frozen and extracted conversation code. `hasPrimary` treated a missing
record as primary because `undefined !== false`; renderer focus returned early
before trying a satellite's particle position. The correction requires the
record to exist. New regressions failed before that correction and pass afterward,
covering primary/source/missing classification and actual satellite camera framing
with the real conversation/particle owners and a substituted GPU backend. This is
an explicit behavior fix, separate from extraction-equivalence claims.

The generic-domain vocabulary guard now scans entire conversation and semantics
owners, including their extracted implementations, and asserts every configured
root exists. Its forbidden vocabulary and test exclusions are unchanged. Final
review found and closed this coverage gap rather than retaining checks only on
the former entry files. The existing guard passes; no Python test identity changed.

### Third-pass structural accounting

| Measure | Before | After |
| --- | ---: | ---: |
| Sources over 1,000 physical lines | 94 | 81 |
| Directories over 15 immediate entries | 61 | 60 |
| Mixed directories, excluding established convention files | 10 | 9 |
| Exception ledger entries | 120 | 107 |

Thirteen resolved source exceptions were removed. Seven retained entries received
exact owner-path changes only; ceilings, reasons and review dates are unchanged.
The native structural check still fails on remaining repository debt, including
pre-existing stale exception budgets. It reports 60 strict directory-width, nine
strict directory-shape, 34 ledger, 16 legacy package-width, one legacy package-shape
and 25 unexcepted source-length errors. Counts overlap and are not a count of
independent defects. No new exception or increased ceiling was introduced.

The Python inventory is 9,983 tests in 1,077 modules: one added host freeze-proof
regression. Tier assignments, support patterns and the single live-test exclusion
are unchanged. Validation and all three inventory-policy tests pass.

### Remaining operational design debt

A read-only investigation reconfirmed the conservative status-unavailable
marker. A failed prior-observation read can create it even when no new fact was
lost; a later successful audit and restart cannot clear an empty marker because
it carries no source, identity or epoch proof. Clearing existing markers would
also have to exclude concurrent reporting loss. No automatic clearing was added.
Unavailable status fences operational actions while ordinary workspace activity
can continue. Prospective handling of safely recognized transient lookup failures
needs a separate, narrow failure taxonomy and regression evidence.

The original audit's MCP startup gap is already closed by the first pass's
reconciliation. Arbitrary lost model/lifecycle observations still have no
universal replay proof. Relevance recovery also retains supported ownership debt:
the operational adapter reaches private planner/currentness/database-session
state. A later correction should keep failure identity in the adapter and put
source selection and typed recovery-proof operations in the existing relevance
owner, preserving final source/promotion validation in the same writer
transaction. This pass leaves those semantics unchanged.

### Third-pass verification and limits

| Check | Result |
| --- | --- |
| Complete Shell interaction suite, bounded to two workers | 1,820 tests in 164 files pass, 48.24 s |
| Complete Shell TypeScript check | Pass |
| Vite production build to a disposable output directory | Pass; no canonical artifact replaced |
| Architecture/import/CLI/HTTP/Shell/connection/ADR/tooling checks | 192 tests pass, 56.171 s |
| Expanded generic-domain vocabulary guard after final path coverage correction | Pass |
| Sequential host, preparation, coordinator, Memory, cancellation and shared FunctionTool freeze consumers | 48 focused checks pass |
| Native callback/custody consumers | All 16 existing cases pass before and after |
| Original model-fact failure scenarios and adversarial validator cases | Two original scenarios plus four focused cases pass |
| Agentic suite preservation and isolation | All 171 cases pass normally and with shuffled files/tests, seed 74921 |
| Spatial extraction before explicit focus correction | All 194 cases pass, including 193 originals |
| Spatial focus correction | Both new regressions fail before the fix; 41 affected cases pass after |
| Explicit fixture classification and production dependency guard | 50 focused cases pass; complete Shell suite also passes |
| Python inventory and policy | Validation and three policy tests pass |
| Changed Python files | Ruff lint and format checks pass for all 24 |
| Final diff | Whitespace and scope checks pass |

The final bounded Shell run also passes the host workspace polling case that
failed under the earlier default-parallel baseline and initial after-run. Its
assertions and timeout were not weakened. TypeScript's installed package lacks
`typescript.js.map`, producing a non-fatal Vite source-map warning while loading
the new syntax-aware dependency test. This does not affect test execution.
The production build also reports bundles over its existing 500 kB warning
threshold; no chunk warning limit or bundling policy was changed.
The dependency guard covers statically resolvable literal imports; arbitrary
computed module names remain outside its scope.

A fresh disposable recovery/session rehearsal also passes. A real pre-dispatch
indexing failure produces Alternate; status/history reads cause no durable writes
or worker dispatch. Two sessions complete with canonical Run/Move evidence while
Alternate persists. Browser retry shows pending recovery, then Normal; the exact
owner promotes. Restart preserves full failure history, both session projections
and all 89 events, with zero recovery or chat redispatch. Owned processes and the
created browser tab were closed; user homes and running services were untouched.

This rehearsal uses real SQLite/event/projection stores, endpoint authority,
session routes, maintenance/recovery owners and production operational-status
components. It uses endpoint-only ASGI composition, deterministic local
model/indexing/grant fixtures and a simple chat form. It does **not** qualify full
Shell navigation, composed Agentic/Spatial rendering, real indexing content,
remote providers, real GPU behavior or the disable-plugin flow. The separate
focus test substitutes only browser drawing/GPU support and verifies actual
camera movement and target visibility; it is not a real compositor trial.

The third-pass fingerprint review preserves all 241 protected ADR, migration,
plugin-source/contract and dependency-configuration files. No new runtime
framework or dependency was introduced. The remaining operational marker and
relevance-owner issues above remain explicit follow-up debt. No exhaustive Python
suite, release qualification, dependent-repository repin, canonical release
artifact, commit or push was performed.

Reproducible aggregate commands (from the repository root, except the final
build command shown with its working directory):

```sh
npm --prefix shell/web run test:interaction -- --maxWorkers=2
npm --prefix shell/web run typecheck
.venv/bin/python -B tools/test_tiers.py validate
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.application.test_service_and_cli_layout_boundaries \
  tests.architecture.plugins.test_runtime_activation_boundaries \
  tests.architecture.computer.test_mounted_and_direct_execution_architecture \
  tests.architecture.models.inference.test_provider_runtime_architecture \
  tests.architecture.models.inference.test_trusted_local_architecture \
  tests.architecture.shell.test_control_boundaries \
  tests.architecture.shell.test_invocation_boundaries \
  tests.architecture.shell.test_display_client_boundaries \
  tests.architecture.connections.test_connection_lifecycle_boundaries \
  tests.architecture.repository.test_accepted_plugin_domain_record_adrs \
  tests.architecture.repository.test_architecture_guard \
  tests.architecture.repository.test_reference_guard_patterns -q
.venv/bin/python -B tools/architecture_guard.py --check
git diff --check
# Working directory: shell/web; disposable build output only.
node node_modules/vite/bin/vite.js build \
  --outDir /tmp/branespace-quality-third-1789720167/shell-build
```

Exact focused commands, baseline failures, source/owner maps, equality checks,
final metrics and logs are retained under
`/tmp/branespace-quality-third-1789720167`. The native-callback evidence is under
`/tmp/branespace-native-callback-split`; test-split evidence is under
`/private/tmp/branespace-agentic-test-split`. The fresh browser/HTTP rehearsal,
including its exact fixture limits and restart comparisons, is under
`/private/tmp/branespace-third-recovery-rehearsal.4f8ki32q`. These are disposable R&D
diagnostics, not canonical release evidence.

## Existing failure closeout after CLI relocation

The CLI regrouping was committed as `e8b7002b`. This R&D follow-up addresses the
eight failures reproduced with the pre-regrouping CLI and test definitions.

Two original response-construction scenarios failed because shared preparation
helpers gained required execution-profile and native-tool arguments, while the
generic ADR-125 callers were not updated. After repairing preparation, an actual
launch exposed a second mismatch: its generic launch composition has no native
tool attributes. The callers now select the original generic profile explicitly
and pass absent native roles. The ordinary native-tool path is unchanged.
The existing preparation regression also checks the exact profile and absence
of native bindings. Independent review confirmed that existing validation rejects
mismatched native roles and preserves approval, currentness, Memory, cleanup and
uncertain-outcome fences. No automatic retry or new authority was introduced.

The Profile-grant failure was a stale expectation. Accepted ADR-159's v4
disclosure scope preserves reviewed intent across ordinary runtime remounts;
fresh Run custody remains mandatory. The CLI test now checks stable exact grants,
fresh binding/review identities, explicit context-grant revocation, unchanged
independent grants, and absence of new Jobs, Runs or provider effects. Permission
review wording now explains that persistence. Grant implementation is unchanged.

Five architecture failures were stale checks. ADR-160's OAuth dispatcher and
settlement trace now have exact owner/member allowances, with negative tests for
other owners, broad imports and unrelated mutations. The frozen local-main
bridge still rejects context authority, while later Accepted ADRs can use their
explicit Agentic context contracts. Relation guards now inspect Git-owned files,
including visible untracked sources, without recursing into ignored checkouts.
A regression proves that even a tracked file under an ignored directory remains
inspected. Import analysis retains its existing static limitations; these guards
do not resolve relative import levels or dynamic imports.

The inventory adds four architecture regressions: 9,987 tests in 1,077 modules.
Module assignments, support policy and the live-test exclusion are unchanged.
No source file or directory was added, no structural exception was introduced,
and no limit was raised. Edited Python files remain below 1,000 lines. Existing
overfull parent directories are unchanged.

Remaining structural totals are 81 sources above 1,000 lines, 59 directories
above 15 entries, nine directory-shape findings and 106 recorded exceptions.
The native guard still reports 34 ledger, 16 legacy package-width, one legacy
package-shape and 25 unexcepted source-length errors; these categories overlap.
The operational unavailable-marker and relevance-owner debts described above
remain separate follow-ups.

### Closeout verification

All eight original failures now pass. The following checks cover 76 distinct
tests; the strengthened preparation scenario was also rerun after its new
assertions were added.

| Check | Result |
| --- | --- |
| Original real CLI construction scenarios, Memory disabled/bound | 2 pass, 25.181 s |
| Construction preparation, initial approval/denial/drift, HTTP execution/duplicate/restart | 15 pass, 193.538 s |
| Strengthened generic-profile preparation regression | 1 repeated case passes, 12.352 s |
| Capability/conversation/reference guards and unchanged SQL boundary | 49 pass |
| CLI grants, real remount/semantic changes/historical isolation, v3/v4 contracts | 8 pass |
| Inventory policy | 2 pass; inventory validation passes |
| Ten changed Python files | Ruff lint and format checks pass |
| Final diff | Scope and whitespace checks pass |

The two construction verification commands were:

```sh
.venv/bin/python -B -m unittest \
  tests.system.agents.runs.test_cli_sequential_response_construction_runtime.SequentialResponseConstructionCliRealRuntimeTests.test_real_main_zero_stage_makes_one_canonical_disclosure_handoff \
  tests.system.agents.runs.test_cli_sequential_response_construction_memory_runtime -q
.venv/bin/python -B -m unittest \
  tests.integration.agents.runs.test_sequential_response_construction_preparation \
  tests.integration.agents.runs.test_sequential_response_construction_initial_challenge \
  tests.system.agents.runs.test_sequential_response_construction_public_http_runtime -q
```

Exact remaining commands and outcomes are retained in
`/tmp/branespace-failure-debt-verification.json`,
`/tmp/branespace-stale-guards-result.json` and the grant evidence directory named
there. Content-free failure traces are under the disposable directory named by
`/tmp/branespace-failure-debt-current.txt`. Fresh disposable fixtures were used;
no uncertain existing operation was replayed. No full Python/Shell suite,
release qualification, live provider test, commit or push was performed in
this closeout pass.

## Optional operational lookup recovery

This R&D pass closes the prospective read-only poisoning described above. A
lookup before model, runtime, lifecycle or relevance work captures an existing
failure's revision only for possible later conditional resolution. If that
lookup fails, no new observation has been lost. Its three adapters now return
no captured evidence without writing the persistent unavailable marker.
Successful work therefore leaves the uncaptured episode unresolved; a failed
operation still publishes its own observation. No post-operation revision lookup
or retry was added.

The change does not classify database error strings or add a recovery state
machine. Status independently validates its current read. With a real SQLite
exclusive lock, HTTP status returns 503; after unlocking, the same endpoint
returns Normal without a restart, new events or a marker. A corrupt payload
still returns 503; an explicit canonical projection rebuild restores Alternate
with the original unresolved failure. The lookup itself repairs nothing.

Lost publication remains different: failure to record an observation during the
same database lock creates the existing empty, private marker, and healthy reads
and restart cannot clear it. Lost reporting context, required evidence reads,
resolution failures and incomplete reconciliation retain their safeguards.
Independent review found only the three intended production function changes,
with no authority, execution, unknown-outcome or revision-fence change.

Six regressions cover real HTTP/SQLite behavior, successful relevance promotion
with a missed capture, and lifecycle delivery with a newer failure arriving
before an older successful delivery returns. Five defect scenarios reproduced
the persistent-marker failure before the fix; the sixth protects lost
publication. All 40 status/relevance/HTTP/ADR checks and all 15 fallback checks
pass. Ruff and formatting pass for the six edited Python files; all are below
1,000 lines, and their directories contain seven, four and five entries.
No new source file, directory, exception, limit or dependency was introduced.

```sh
.venv/bin/python -B -m unittest \
  tests.integration.operational_failures.test_status \
  tests.integration.operational_failures.test_relevance \
  tests.integration.operational.test_http_operational \
  tests.architecture.repository.test_accepted_operational_failure_adr -v
.venv/bin/python -m unittest \
  tests.integration.substrate.status.test_operational_fallback
.venv/bin/python -B tools/test_tiers.py validate
```

The first command passes 40 tests in 39.503 s; the second passes 15 in 11.859 s.
Both inventory-policy tests also pass (3.464 s), for 57 distinct passing checks.
The inventory is now 9,993 tests in 1,077 modules, with the same module assignments,
support policy and live exclusion. Exact commands, baseline/after logs and
inventory-policy evidence are linked from
`/tmp/branespace-status-recovery-verification.json`.

Existing empty markers remain intentionally untouched: they cannot distinguish
an old failed lookup from a genuinely unrecorded failure. A failed startup
reconciliation/audit also still withholds status until a fresh successful
initialization; status reads do not rerun that work. This pass does not claim
recovery from either condition. Relevance's private-owner coupling remains
separate debt. No live home was changed, and no full Python/Shell suite, release
qualification, commit or push was performed.

## Relevance recovery ownership

This R&D pass closes the private-owner coupling identified above. Operational
recovery now calls public operations on the existing relevance maintenance
owner. Relevance owns exact-record reads, current authority checks, bounded
startup enumeration and promotion proof. Canonical source selection lives in
the existing canonical-source module. Operational recovery retains failure
identity, evidence, action mapping and the original-Job guard for unknown
outcomes. This restores the existing ADR-161/ADR-167 ownership boundary without
a new architecture decision, package, protocol or dependency.

The final proof still uses the supplied writer connection inside the failure
resolution transaction. It does not open another session. A real domain-record
creation regression proves that the check sees the writer's uncommitted corpus
revision while a separate reader still sees the prior revision. A second check
verifies that source advancement between preliminary proof and result recording
leaves the episode unresolved. The exact recovery test also runs through a view
that exposes only the owner's public operations.

The new architecture check rejects private attribute access, private relevance
imports and direct storage imports in the operational adapter. It fails on the
original adapter and passes after the change. AST comparisons confirm unchanged
failure identity, evidence, action and observation construction, including the
canonical digest body. A further 36 comparisons verify the relocated source and
proof rules and unchanged existing maintenance methods. Independent review
found no supported production regression; its transaction-custody challenge
led to the real uncommitted-write test above. Exact acquisition generation,
binding, grants, unknown outcomes and the previous optional-lookup fix remain
intact.

The broader consumer run exposed one pre-existing incomplete test double in
generation currentness. Running saved pre-refactor modules reproduced the same
missing `source_authority_id` error. Its shared coordinate fixture now supplies
the existing source identity contract, and its route supplies the source plugin
identity. All test assertions remain unchanged. Removing duplicated fixture
construction keeps that already oversized file at its existing 1,183-line
ceiling; no exception was added or expanded.

### Ownership verification

| Check | Result |
| --- | --- |
| Operational relevance integration module and new boundary check | 15 pass, 22.674 s |
| Strengthened exact recovery/source race, maintenance consumers, application boundaries and operational ADR checks | 50 pass and the pre-existing fixture error, 412.728 s |
| Corrected generation-currentness class | 3 pass, 32.187 s; formerly failing case passes again on final source, 10.587 s |
| Final real writer-transaction regression | 1 pass, 11.279 s |
| Inventory policy | 2 pass, 3.595 s; inventory validation passes |
| Seven affected Python files | Ruff lint and format checks pass |
| Final diff | Scope and whitespace checks pass |

These runs cover 65 distinct tests with passing results after the fixture
correction. The wider run was not repeated wholesale after that test-only fix.
Exact commands and logs are recorded in
`/tmp/branespace-relevance-ownership-verification.json`; independent equivalence
and fixture evidence is under
`/tmp/branespace-relevance-recovery-owner.3ilrld`. These are disposable R&D
diagnostics, not release evidence.

The inventory adds one architecture test: 9,994 tests in 1,077 modules, preserving
all previous identities, module assignments, support policy and live exclusions.
The four affected production modules contain 317, 197, 955 and 383 lines; the
architecture and operational integration modules contain 925 and 537 lines.
No files or directories were added. The existing 33-entry relevance service
directory, 19-entry relevance integration directory and wider structural debt
remain unchanged. No global limit or exception ledger changed.

This closes relevance recovery ownership. Existing unavailable markers and
failed startup initialization retain the limitations recorded in the preceding
section. No live home was changed, and no full Python/Shell suite, release
qualification, live provider test, commit or push was performed.

## Mixed-directory review and first structural fixes

The preceding recovery work was committed as `b36ad309`. This R&D pass reviewed
all nine remaining mixed directories and removed three source/test layout
violations. The established checker still reports the other six; review does
not create an exception or declare them compliant.

| Directory | Disposition |
| --- | --- |
| `branespace/data_layer/sqlite` | Resolved mixing: dependency memo moved to `database/`; canonical profile-change reader moved to `events/`. Existing width debt remains. |
| `tests/unit/app/services/relevance` | Resolved mixing: the sole nested planner test joins the parent as `test_host_projection_planner_protocol.py`; 14 files. |
| `shell/web/src` | Resolved mixing: entrypoint joins `bootstrap/`; the KaTeX declaration joins its Agentic workspace consumer. Eight child directories, no direct files. |
| `shell/web` | Proxy, proxy tests and Node server moved into `serving/`. Seven root files retain npm/Vite/HTML entrypoint and documentation roles; 11 total entries. Exact convention review remains open. |
| Repository root | Retain packaging, legal, configuration and discovery paths. Metadata mixing is justified for review; width and strict-policy findings remain. |
| `.github` | Retain `SECURITY.md` beside `workflows/`; both have established consumer/discovery roles. No blanket Markdown exemption. |
| `docs/adr` | Retain the sole register, decision identities, legacy map and exact `companions/` convention. Reorganization requires coordinated governance/path review. |
| `docs/release` | Retain exact source/bundle members and integration-contract links. A clean regroup would change pinned contract bytes; handle with the release contract. |
| `tools` | Genuine layout debt remains. Regrouping requires coordinated command admission, source-digest and isolated-execution changes; a path-only edit is insufficient. |

The three Python files moved byte for byte; 17 consumers received import-path
updates, with normalized AST equivalence across all 20 affected files. Cold
imports retain shared type identity. The five Shell moves preserve their bodies
apart from required relative paths. Bootstrap still scrubs the launch fragment
before the dynamic Shell import, and the Node server's default asset root still
resolves to `shell/web/dist`. The installed pinned artifact uses the separate
Python server under `shell/runtime`, so its members and validators are unchanged.

The stop-services helper recognizes both exact repository-owned Node server
paths. This preserves cleanup of a process launched before relocation without
matching unrelated `server.mjs` processes. Its new regression starts disposable
listeners, verifies dry-run behavior, and stops each exact fixture. Existing
unrelated-process rejection remains covered. Independent challenge review found
no supported regression and reproduced 15 mechanical-equivalence checks.

The tools review produced a cohesive 51-file relocation map, but also demonstrated
why it must be a separate contract-aware change. Exact release/zero-skip command
paths select isolated-execution checks; blindly renaming a release command can
make it fall into ordinary-command classification. Acceptance procedures hash
their complete command records, and accessibility probe digests include source
paths as well as bytes. Future regrouping must update those exact rules and
their negative tests together, preserve historical evidence identities, and
avoid permissive basename aliases or automatic requalification. The map and
reference analysis are under `/tmp/branespace-tools-regroup-analysis.json` and
`/tmp/branespace-tools-reference-analysis.json`.

### Structural verification

| Check | Result |
| --- | --- |
| Planner, source coordinates, profile changes, real SQLite memo rollback/currentness, Memory and relevance HTTP consumers | 41 pass |
| Import/core boundaries and architecture-guard cases | 55 pass |
| Inventory policy after final test addition | 2 pass, 3.660 s; inventory validation passes |
| Shell startup/transport/presentation interaction cases | 24 pass |
| Shell architecture checks | 3 pass |
| Development-service process fixtures | 4 pass, including both old/new Shell paths |
| TypeScript, disposable Vite build, real Node serving | Typecheck/build pass; four HTTP checks pass with the default asset path |
| Changed Python sources and final diff | Ruff lint/format pass for 23 files; whitespace/scope review passes |

The focused results cover 105 Python tests and 24 Shell tests. The first combined
architecture run encountered one inventory mismatch while the new stop-services
test was being added; refreshing the final inventory and rerunning its two
policy tests resolved it. No production failure was involved. The build retains
its existing chunk-size warning; the focused Shell run reports a dependency
sourcemap warning. Exact commands, logs and review evidence are indexed by
`/tmp/branespace-mixed-layout-verification.json`.

All previous test identities are retained except the eight planner cases'
module-path relocation; one process regression is added. Inverting the move
and removing that addition reproduces every prior count and digest. The final
inventory has 9,995 tests in 1,077 modules, with categories, support policy and
live exclusion unchanged.

Mixed-directory findings decrease from nine to six, and the sole legacy
Python-package shape violation is gone. The existing SQLite package ceiling
decreases from 34 to 32. All destination leaves contain at most 15 entries;
no source-size violation or exception is introduced. The wider totals remain
81 oversized sources, 59 overfull directories and 106 exceptions. The native
guard remains red for six directory-shape, 59 directory-width, 34 ledger,
16 legacy package-width and 25 unexcepted source-length findings; categories
overlap. No exclusion or global limit changed. This structural batch remains
uncommitted; no full Python/Shell suite, live provider, release qualification,
repin, canonical artifact or push was performed, and no live home was changed.

## Remaining six mixed directories

The preceding structural batch was committed as `22575ed7`. This follow-up
remains R&D and closes all six remaining mixed-directory findings. It moves
51 tools into their existing or cohesive repository, compatibility, release,
development and Web Shell owners, and 13 release documents into runbooks,
qualification and Web Shell guidance. Tool entrypoints, imports, CI, current
developer commands, copied-runner fixtures and source readers use the new paths.
No forwarding modules were introduced.

The repository owner explicitly approved **“Approve the five exact conventions”**
on 2026-09-18. `tools/repository/layout_conventions.py` records those five exact
directory/file sets, their reasons, approving owner and 2026-10-31 review date:
repository root (12 files), `.github` (1), `docs/adr` (82), `docs/release` (4)
and `shell/web` (7). These 106 filenames match the approved proposal exactly.
The allowance applies only to mixing, within the approved dates. New filenames,
copied layouts and descendants receive no allowance; width, source-size and
discovery rules remain unchanged. Three regressions exercise those limits,
including an oversized approved Vite configuration and expiry.

The tools root now contains 15 directories and no direct files. New tool leaves
contain at most 12 files; the existing four-role support leaf has 15. The release
documentation root has four reviewed files and five directories; its largest
leaf has eight entries. The ADR register and decision identities retain their
governed locations and bytes.

### Preserved contracts and focused evidence

Release and zero-skip commands retain exact isolated-interpreter admission;
their new paths are updated together with closed procedure records and negative
checks. All 48 procedure records differ only by approved tool-path substitutions.
The accessibility probe still hashes all five source members, including their
paths. Supported direct and module entrypoints retain their invocation forms
and repository-root resolution.

Source documentation paths are now explicit and separate from unchanged bundle
member names. Exact pinned Git-blob verification remains in place. The two
integration contracts, eight schemas, license, acceptance audit and three moved
templates retain their bytes. Editable bundled guidance labels Source and Bundle
links where the layouts differ; 49 local links are checked in their applicable
context. Historical evidence and frozen pins were not rewritten.

| Focused check | Result |
| --- | --- |
| Architecture guard, including exact metadata conventions | 23 pass, 0.106 s |
| Release documentation, accessibility review and bundle role checks | 29 pass, 0.603 s; includes 49 link checks |
| Final release consumer run | 86 pass, 22.033 s |
| Source-staging test after moving to its repository owner, and strict CLI parser | 2 pass, 0.410 s |
| Zero-skip and release CLI isolation | 14 pass, 0.656 s |
| Artifact, legal scope, candidate, accessibility preparation and probe paths | 42 pass, 31.054 s |
| Browser process custody, interpreter and source-repository checks | 33 pass; one pre-existing build-profile failure, 8.796 s |
| Direct/copied four-role entrypoints; final shared-path and fixture refinements | 2 pass, 0.219 s; 5 pass, 1.081 s |
| Final inventory policy | 2 pass, 3.574 s; inventory validation passes |
| Final affected Python sources | Ruff lint and format checks pass for 278 files |

Rows overlap and are not a count of distinct tests. Initial relocation runs
exposed stale paths, incomplete existing fixtures and sandbox-denied process
inspection. The affected paths and fixtures were corrected and focused checks
rerun, with local process-inspection permission where needed. Test-only repairs
preserve the existing signature placeholder contract, include two already
implemented CLI commands, and distinguish the current source migration inventory
from the frozen installed release profile. No production assertion was relaxed.

One check still fails:
`QualifiedReleaseCommandTests.test_qualified_builder_uses_isolated_exact_python`.
Its disposable build reaches the pre-existing release profile, which expects
23 migrations while current Core contains 62. Core and packaging inputs are
unchanged from `22575ed7`; builder/archive bytes and release-identity non-import
AST also match that baseline. The failure is preserved and the frozen profile
was not changed. This is outstanding release-profile debt, not passing release
qualification.

Independent challenge found no supported regression in command admission,
source identity, bundle roles or convention scope. Its 16 mechanical probes
pass. Relocated Python bodies match after exact import/path/root-depth
normalization in 48 of 50 files; the two intentional differences are the
reviewed layout policy hook and separate source documentation constants.

Exact commands, logs, maps and baseline proofs are indexed by
`/tmp/branespace-remaining-six-verification.json`, with the documentation detail
in `/tmp/branespace-release-doc-relocation-verification.md` and tooling evidence
under `/tmp/branespace-tools-regroup-1789738411/`.

### Remaining structural debt

The final inventory contains 9,998 tests in 1,077 modules. Reversing the single
source-staging test move and removing the three new guard tests reproduces every
previous inventory count and digest. Categories, module assignments, support
policy and live exclusions are unchanged.

Mixed-directory findings decrease from six to zero; overfull directories
decrease from 59 to 57. There are still 81 oversized sources and 106 legacy
ledger exceptions, alongside the five newly approved layout conventions. The
release CLI test ceiling decreases from 1,045 to 1,029 lines. Two longer import
paths are handled through owner-module imports and a shared script constant,
preserving their existing 1,033/1,039-line ceilings without increasing budgets.

The final guard checks 681 owned directories and remains red for 57 directory
width, 34 exception-ledger, 16 legacy package-width and 25 unexcepted source-size
findings; these categories overlap. No global limit changed. This follow-up
batch remains uncommitted. No exhaustive Python/Shell suite, live provider,
release qualification, repin, canonical artifact or push was performed, and
no live home was changed.

## Directory-width remediation, first wave

The completed mixed-layout work was committed as `5cd6a44b`. This R&D wave
resolves 12 of the 57 directories over 15 owned immediate entries. It follows
existing feature, contract and execution owners; it introduces no new domain
owner, authority, durable identity, public API or state-machine rule.

| Directory | Before | After | Organization |
| --- | ---: | ---: | --- |
| `shell/web/src/contracts` | 33 | 13 | Leaves mirror the existing bridge owners. |
| `shell/web/src/styles` | 33 | 5 | Foundation, chrome, workspace, system and setup; the central cascade remains ordered. |
| `tests/architecture/repository` | 21 | 15 | Six feature ADR tests join their existing feature test owners. |
| `tests/contract/authorization` | 16 | 5 | Protocol, registration, ceremony and runtime contracts. |
| `tests/contract/extensions/catalogs` | 16 | 4 | Manifest declarations, inert discovery and skills. |
| `tests/contract/tools` | 19 | 3 | Agent and remote-tool contracts. |
| `tests/integration/extensions/authorization` | 29 | 5 | Discovery, registration, lifecycle and catalog workflows. |
| `tests/integration/extensions/mcp_gateway` | 26 | 5 | Catalog, clients, commands and transport. |
| `tests/unit/release` | 52 | 11 | Ten release owners; the direct-gate test joins the existing gate-runner tests. |
| `tools/release_support` | 16 | 15 | Direct-gate execution joins its existing gate-runner owner. |
| `tools/web_shell_acceptance_phases` | 33 | 14 | Retains the 13 executable rows; helpers join acceptance, artifact, runtime harness and spatial probe owners. |
| `branespace/app/services/memory/operation_invocations` | 16 | 12 | Prepared-profile coordination joins the existing operation-coordination owner. |

The explicit map contains 248 file moves and 28 inert Python package markers.
Destination leaves stay within 15 entries; no new mixed or overfull directory
is introduced. There are no forwarding files or new structural allowances.
The tools root remains at 15 entries. All public plugin-author API paths, SQL
migration resources, production plugin catalog paths and ADR identities remain
unchanged.

### Behavior and identity checks

Shell comparison preserves 545 resolved dependency targets and 319 source
bodies. Styles retain their declaration bytes apart from exact import paths;
all 19 layout imports and the bootstrap tokens/layout/registry order are
unchanged. Forty stylesheet test inputs and seven README links resolve at their
new locations. Styles remain centrally composed rather than moving into lazy
components and changing when global rules load.

The direct-gate implementation is byte-identical. Its existing public lazy
export still returns the canonical implementation. The acceptance catalog
retains its 13 row identities and order, shared Context identity, three repository
roots and exact five probe-source members. New source paths affect prospective
digests as intended; historical evidence, signatures and pins were not rewritten.
Independent review found one stale relative import after relocation; it was
corrected, exercised, and followed by resolved-relative-target comparisons
across the affected tools.

Memory's four moved files retain their bodies and 1,000/41/400/356-line sizes.
Thirty-six cold imports and 80 exact imported-object identity checks confirm
that consumers share the same canonical classes and guards. Both architecture
allowlists were retargeted one for one. Prepared-pair admission, revocation,
currentness and fanout behavior retain their existing owner and semantics.

The global inventory remains exactly 9,998 tests in 1,077 modules. An explicit
map accounts for 154 moved test modules and 1,442 changed module-prefixed test
IDs; the complete resulting ID multiset matches that map. Every lane count,
category, support rule and live exclusion is unchanged. Recursive discovery
also independently verifies the 920 authorization/catalog/tool/MCP tests.

| Focused verification | Result |
| --- | --- |
| Six relocated feature ADR modules | 18 pass, 0.013 s |
| Shell interactions and source-boundary checks | 190 interaction tests and 39 architecture tests pass; typecheck and disposable build pass |
| Final-layout acceptance helper consumers | 187 pass, 11.575 s |
| Final direct-gate tests | 21 pass, 2.747 s |
| Release relocation root/path/process checks | 29 pass; one baseline host-envelope mismatch |
| Authorization, ceremony, MCP and saved-choice scenarios | 11 pass before/after; final run 47.431 s |
| Memory coordination, pair currentness and real fanout scenarios | 7 pass before/after, 128.140/126.291 s; 2 strict architecture checks pass |
| Global inventory policy | 2 pass, 4.177 s; inventory validation passes |
| Final changed Python files | Ruff lint and format checks pass for 310 files |

Rows overlap. The initial five-module Memory baseline was stopped after fixture
cost showed it was too broad for this refactor; it is not a completed passing
suite. The seven bounded scenarios above replaced it. Process-inspection checks
initially blocked by the sandbox were rerun with the required local permission.

Existing failures remain explicit. The selected catalog run has the same three
failures before and after relocation: semantic-only activation expectation,
conversation contract inventory and model contract count. Four installed-gate
fixture errors reproduce against exact `5cd6a44b` definitions: three patch a
nonexistent symbol, and one omits a mocked checkout parent directory. One
release-custody fixture pins Python 3.14.5/macOS 26.5.2 and fails the current
host-envelope check; exact pre-move definitions reproduce it. An unmoved native
tool ADR test also fails its pre-existing 300-line assertion against a 305-line
document. None of these expectations or production rules was weakened to make
the refactor pass. The earlier 23-versus-62 migration release-profile failure
was not rerun or changed.

Independent challenge examined resolved import targets, class/guard identity,
CSS order, all 152 authorization/release test and fixture moves, root-depth
adjustments and exact architecture scopes. No supported regression remains.
Exact maps, commands, logs and baseline evidence are indexed in
`/tmp/branespace-directory-width-verification.json`.

### Current debt and next boundaries

Overfull directories decrease from 57 to 45; mixed-directory findings remain
zero. The 81 oversized sources remain separate debt. Six resolved package
budgets are removed, reducing the legacy ledger from 106 entries to 100. Nine
source-size records follow their moved files, and the shared four-role fixture
ceiling decreases from 1,033 to 1,032 lines. Other ceilings, owners and expiry
dates remain unchanged, including pre-existing stale CSS ceilings.

The final guard checks 729 owned directories and still reports 45 width,
31 exception-ledger, 13 legacy package-width and 25 unexcepted source-size
errors. These categories overlap; the repository is not globally compliant.

The remaining widths require further bounded work. The 17-entry Agent-run HTTP
leaf has coherent model-profile, sequential, function-tool and defaults groups;
its next refactor should compare registered routes and OpenAPI identities.
The 28-entry OAuth contract package can regroup private modules while retaining
its exact public facade and digest vectors. Migration resources need coordinated
loader and wheel-package-data changes preserving all versions, names and
checksums. Production plugin nesting changes Accepted one-level discovery and
durable source identity. Root metadata and the ADR corpus likewise need explicit
consumer and governance review. These are recorded findings, not exceptions.

This width-remediation wave remains uncommitted. No exhaustive Python/Shell
suite, live provider, release qualification, repin, canonical artifact or push
was performed, and no live home was changed.

## Directory-width remediation, second wave

This R&D wave resolves another eight overfull directories, reducing the current
count from 45 to 37. Its baseline is the existing dirty first-wave tree, not
`5cd6a44b`; previous uncommitted work is preserved. No public protocol, durable
owner, permission rule, migration, plugin catalog identity or state-machine
semantics change.

| Directory | Before | After | Organization |
| --- | ---: | ---: | --- |
| `branespace/surfaces/http/features/agent_runs` | 17 | 5 | Model profiles, sequential runs, function tools and defaults. |
| `branespace/plugin_api/contracts/connection_authorization_oauth_v1` | 28 | 6 | Private protocol, operation records, discovery, authorization and journal leaves; the public facade stays in place. |
| `tests/integration/memory/operations` | 17 | 4 | Planning, database facets and execution; existing drivers stay with their cases and support. |
| `tests/integration/memory/profile_data` | 16 | 4 | Operation facets, provider admission and provider runtime. |
| `tests/integration/memory/profile_routing` | 17 | 4 | Caller evidence, plan admission and fanout. |
| `tests/unit/agents/runs` | 17 | 15 | Two application binding/context tests join the application-service owner. |
| `tests/integration/substrate/local_access` | 17 | 15 | Two CLI suites join the existing capability-invocation and connection owners. |
| `tests/system/memory/acceptance` | 17 | 15 | Two sealed provider fixtures move to a sibling fixture leaf. |

The exact map contains 96 file moves and 20 empty or docstring-only package
markers. All destination leaves fit within 15 immediate entries. Comparison
against the 4,124 pre-wave owned-file hashes identifies only those moves,
127 import/path consumers and the intended manifest, ledger and report edits.
No unexpected addition, deletion or modification is present.

### Compatibility and discovery evidence

The complete HTTP route inventory and OpenAPI output are byte-identical under
the same fixed Python hash seed: 219 registered routes, 168 OpenAPI paths and
307 schemas. Existing duplicate operation-ID warnings for browser-binding
catch-all routes are unchanged and outside this refactor. The actual route,
contract and schema discovery sets retain 42, 38 and 36 files respectively,
modulo the exact path map. Strict architecture allowlists follow the same
routes one for one. Existing 1,472-line composition and 4,285-line session-test
consumers do not grow; the latter now qualifies three classes through their
canonical contracts module, with exact object identity checked.

OAuth keeps its public import facade and 68 exports. Private Python module
coordinates change; repository inspection found no durable serialization or
wire-identity consumer of those coordinates. Definitions move once, and all
private importers target their canonical new owner. No compatibility stubs,
`__module__` overrides, suppressions or new dependencies are introduced.
The before/after comparison preserves all exported signatures and public
members, 33 frozen values, 18 normative companion JSON blocks and five
capability-package digests. Three cold entry orders retain 45 class definitions
and 141 canonical imported bindings without duplicate class identities.

Memory's 47 test/case/support modules retain their existing families. Recursive
discovery preserves all 280 test IDs modulo module prefixes and all 27 driver
class MROs. The two sealed acceptance fixtures retain their exact bytes and
SHA-256 values. The host and fresh child process resolve the same new module,
source path and digest; the embedded script is compared independently. Its
1,000-line proof module is byte-identical, and the 54 stationary acceptance
test IDs remain unchanged.

The global inventory retains exactly 9,998 tests in 1,077 modules. There are
27 moved test modules and 332 changed module-prefixed test IDs, all accounted
for by the explicit map. Every lane count, category, support rule and live
exclusion remains unchanged. Collection evidence does not imply execution of
the complete suite.

### Focused verification

| Check | Result |
| --- | --- |
| HTTP real scenarios | 24 pass before/after, 22.933/23.016 s |
| HTTP strict architecture and exception-graph cases | 8 + 2 pass, 4.361 + 0.053 s |
| OAuth contract tests | 100 pass before/after, 0.401/0.430 s |
| OAuth authorization scenarios and focused architecture | 8 pass before/after, 74.872/76.789 s; 3 architecture checks pass, 0.020 s |
| Memory integration scenarios | 7 pass before/after, 96.250/98.288 s |
| Relocated unit/CLI suites | 45 pass and the same 7 baseline failures before/after, 108.178/109.540 s |
| Memory acceptance fixture scenarios | 5 pass, 46.510 s |
| Global inventory policy | 2 pass, 3.806 s; exact mapped inventory preserved |
| All 243 Python files touched in this wave | Ruff lint and format checks pass |

Rows may overlap. These are focused conformance checks, not release
qualification.

The relocated unit/CLI slice has the same seven failures before and after:
four capability-invocation cases lack the legacy `permission_gate_probe` or
`provider_probe` source plugins, and three connection cases lack the `openai`
source plugin. Exact mapped failure IDs and messages match. These are existing
fixture debts; no production rule, assertion or test selection was weakened.
Previously recorded unrelated failures remain unresolved and were not rerun.

Independent challenge verifies all 96 moved-source hashes against the dirty
baseline and compares all 96 source bodies/import sets plus all 127 consumer
bodies/import sets after the documented exact path and lookup adaptations.
All 20 new markers are inert. It also checks HTTP API bytes, OAuth public and
frozen values, Memory discovery/MRO/fresh-child evidence and the unchanged
fixture failures. No actionable finding remains. An owned non-Python reference
scan finds no stale exact old paths or module names.

Exact commands, maps, snapshots and logs are indexed in
`/tmp/branespace-width-wave2/verification.json`. The global inventory policy
checks are the two `RepositoryArchitecturePolicyTests` methods
`test_test_tier_manifest_covers_current_inventory` and
`test_test_tier_partition_rejects_inventory_drift`. The structural comparison
uses `tools.repository.architecture_guard.check_repository(Path.cwd(),
today=date(2026, 9, 18))` against the first-wave findings after explicit path
mapping.

The resolved OAuth package budget is removed, reducing the exception ledger
from 100 entries to 99. No ceiling, owner or review date is widened. All 81
oversized sources remain separate debt. The final guard checks 749 owned
directories and reports 37 width, 30 exception-ledger, 12 legacy package-width
and 25 unexcepted source-size errors; these categories overlap. Mixed-directory
findings remain zero, and the exact comparison introduces no new finding.

Both width waves remain uncommitted. No exhaustive Python/Shell suite, live
provider workflow, release qualification, repin, canonical artifact rebuild or
push was performed, and no live home was changed.

## Directory-width remediation, third wave

R&D mode. The first two directory-width waves were committed together as
`1f8b8e8a` (`Reduce directory width across contracts, surfaces, tools and tests`).
Their 4,144 owned file hashes matched the verified snapshot before that commit.
This third wave is a separate, uncommitted change against that clean baseline.

### Scope and placement

| Directory | Immediate owned entries, before → after |
| --- | --- |
| `tests/integration/agents/runs` | 112 → 6 |
| `tests/integration/agents/function_tool_preparation` | 40 → 5 |
| `tests/integration/agents/function_tools` | 22 → 4 |
| `tests/integration/agents/function_tool_approval` | 17 → 4 |
| `tests/system/agents/runs` | 37 → 5 |
| `branespace/data_layer/sqlite/agent_run_delegations` | 17 → 15 |

The test layout follows existing responsibilities: lifecycle, invocation,
composition, sequential execution, response construction, preparation,
approval, and public access. The explicit map relocates 223 test/support files
and two SQLite implementations. Twenty-eight empty Python package markers
enable ordinary discovery. Redundant basename prefixes are shortened where the
new directory already names the responsibility; existing imported aliases
preserve local bindings.

SQLite's sequential computer-operation implementation and inspection-integrity
helper move into the existing `computer_executions` owner. Both implementation
files retain their exact bytes, including SQL and event/table identities.
The existing delegation facade continues to export the same objects. A larger
four-module move was rejected after cold imports exposed an initialization
cycle through the delegation store; the two independent modules avoid that
cycle without new forwarding modules or lazy imports.

The 16-entry conversation service remains visible debt. Its modules form one
existing owner, and merging its small shared relation helper into an already
large query implementation would reduce a count without improving cohesion.
It needs a considered responsibility split in a later slice.

### Compatibility and discovery evidence

The 111 integration-run modules retain 821 test IDs and 116 driver class
hierarchies. The 76 function-tool modules retain 596 IDs, 111 class hierarchies,
and 429 fixture bindings. The system grouping retains 203 IDs. These counts
refer to mapped collection and identity evidence, not execution of every test.

One repository-root lookup changes its parent depth to match the move. Two
fresh-process module strings follow the exact map. Logical fixture identities
such as `tests.dynamic_agent_callback*` and their declaration hashes remain
unchanged. Active release-procedure selectors and their strict test templates
follow the relocated test modules; procedure IDs and other metadata do not
change. Historical reports retain the coordinates of their original evidence.
No compatibility lock, signature, frozen artifact or canonical evidence is
repinned or regenerated.

### Focused verification

| Check | Result |
| --- | --- |
| Integration-run scenarios | 12 pass before/after, 141.113/145.194 s |
| Function-tool preparation/execution/approval scenarios | 10 pass before/after; after families 52.668/34.620/39.848 s |
| System scenarios | 7 pass and the same 1 method fails before/after (3 subcases), 44.600/44.801 s |
| SQLite operation and inspection scenarios | 6 pass before/after, 64.846/67.948 s |
| Global inventory policy | 2 pass, 3.890 s; exact mapped inventory preserved |
| All 281 affected Python files | Ruff lint and format checks pass |

Rows may overlap. These are focused conformance checks, not release
qualification.

The dynamic-callback fresh-process durability method already failed its
success/failure/running subcases at the committed baseline, reporting
`dynamic callback inspection invalid.` The after-run comparison preserves
the same mapped failure identities and full traceback messages; assertions and
fixtures are not weakened. Previously documented unrelated failures are outside this slice.

A disposable pre-move test wrapper initially selected unittest discovery by
mistake. It was stopped after 267.890 seconds and is not conformance evidence;
its partial log is retained. All 4,144 owned source hashes still matched the
commit afterward. The corrected runner asserted its exact 4/3/3 selections;
all ten intended baseline scenarios passed. Initial sandbox loopback-bind
errors were rerun with the required socket access and are not product failures.

The global inventory retains exactly 9,998 tests in 1,077 modules: 214 test
modules and 1,620 module-prefixed IDs are remapped one for one. Every lane count,
category, support rule and live exclusion is unchanged. Both inventory-policy
checks pass. Ruff lint and format checks pass for all 281 affected Python files.

The owned-file comparison accounts for exactly 225 moves, 28 empty package
markers, 29 stationary consumers and the intended manifest, ledger and report
changes. No unexpected source addition, deletion or modification is present.
Only two historical development reports/plans retain old non-Python references;
active selectors have none.

Four resolved package budgets are removed and four source-size records follow
moved paths, reducing the ledger from 99 to 95 entries. Ceilings and approval
metadata are unchanged. The global guard checks 777 owned directories and
reports 31 width, 27 exception-ledger, nine legacy package-width and 25
unexcepted source-size errors; these categories overlap. All 81 oversized
sources remain separate debt. Mixed-directory findings remain zero, and the
exact mapped comparison introduces no new finding.

Independent challenge compares all 225 moved sources and 28 stationary Python
consumers against their committed hashes and mapped AST/import identities;
76 moved files retain their exact bytes. It verifies the 28 inert package
markers, nine selector inventories, SQLite import closure and facade, and both
999-line system files. A targeted AST scan of 906 candidate Python files finds
no stale old imports or module literals. The reviewer also checks all focused
results, including the unchanged restart failure. No actionable finding remains.

Exact commands, maps, snapshots and logs are indexed in
`/tmp/branespace-width-wave3/verification.json`. This is focused structural
conformance evidence. No complete product suite, release qualification,
dependent-repository repin, canonical artifact rebuild or push was performed.
