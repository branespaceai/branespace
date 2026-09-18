# Codebase quality and structure audit — 2026-09-18

Status: R&D audit; findings and proposed remediation, not architecture authority or release qualification.

The audit confirms deterioration in maintainability and verification. The strongest evidence is not file length alone: the committed test inventory blocks CI before regression execution; some architecture checks confuse unrelated operations with SQL; several extractions still share an entire owner's private state; and a reproduced operational-status defect allows an unrelated success to clear a failure. Repair the verification feedback and the demonstrated defect before undertaking larger reorganizations.

No product source, exception budgets, user home, or running services were changed for this audit. The only repository addition is this report. Proposed repairs below have not been implemented or qualified.

## Scope and method

- Applied the `elite-software-engineering` skill, its repository/design and review guidance, root `AGENTS.md`, and the governing Accepted ADRs for the inspected boundaries.
- Repository-wide structural inventory covered tracked and nonignored untracked files, including tracked fixtures. Ignored dependencies and caches were excluded. Semantic review concentrated on recent growth in sequential execution, Agent Sessions, Memory authority, Shell lifecycles, verification tooling, and the current operational-failure feature.
- Reviewed source, historical snapshots, current diffs, import relationships, exception budgets, CI configuration, and selected executable checks. Four independent focused reviews covered backend ownership, Shell ownership, verification guards, and operational failures; the coordinating review checked representative evidence and consolidated the findings.
- Baseline: `1e387a5c9124a5e1610aaa2d0338732599c46cc2` plus the existing dirty operational-failure worktree. Measurements precede this report. The SHA-256 of the sorted path/content-hash map for the 3,915 inventoried files is `5264da115de2d12d7402d71693b28292149702b39aeff5c9e3d737e7d36faf86`.
- This is not a line-by-line semantic audit of every module, a security audit, a real-provider acceptance run, or a claim of whole-product correctness. Independent Registry/provider repositories were not audited.

## Measured change

Physical source lines use the existing architecture guard's source suffixes. “Shell” excludes `.test.` and `.integration.` files; those join Python tests in “Tests.” Core is `branespace/`. These counts include comments and declarations, not only executable statements.

| Snapshot | Core lines | Shell lines | Test lines | Source files over 1,000 lines | Exception entries |
| --- | ---: | ---: | ---: | ---: | ---: |
| Aug 26 — `5c9e7717` | 351,974 | 45,933 | 418,469 | 34 | 49 |
| Sep 1 — `03b74d4a` | 406,657 | 72,874 | 477,203 | 80 | 96 |
| Sep 9 — `c790765c` | 521,926 | 98,583 | 578,850 | 98 | 128 |
| Sep 17 — `1e387a5c` | 541,489 | 104,732 | 617,818 | 103 | 130 |
| Sep 18 — audited worktree | 544,476 | 105,399 | 620,200 | 103 | 131 |

Core plus Shell grew approximately 63% since August 26; test lines grew approximately 48%. This measures growth, not unnecessary code: new capabilities and custody requirements account for some of it. The current uncommitted feature adds 2,987 Core lines, 667 Shell lines and 2,382 test lines relative to HEAD, and introduces no additional file over 1,000 lines. The broader degradation predates it.

The current 103 oversized sources comprise 58 Core/Shell production files and 45 test files. There are 66 directories with more than 15 immediate entries under an all-file-type inventory. Fourteen directories mix files and subdirectories after ignoring Python convention modules. These are review candidates, not 80 proven violations: root metadata, documentation, migrations and other legitimate conventions require classification against the skill. Previously approved exceptions remain explicit exceptions, not evidence that the underlying debt disappeared.

| Hotspot | Current size | Why it merits inspection |
| --- | ---: | --- |
| `app/services/agent_runs/sequential` | 187 Python files including `__init__.py` | Several custody flows share state and imports; existing ledger counts 186 non-convention children. |
| `shell/web/src/host` | 104 immediate entries | Workspace, installed views, bootstrap and system surfaces share a broad directory. |
| `shell/web/src/bridge` | 92 immediate entries | Multiple protocol families and their tests share a broad directory. |
| Agentic `module.ts` | 5,664 lines | Session execution and artifact presentation lifecycles share one controller. |
| Spatial `module.ts` | 4,308 lines | Media admission and disposal are coupled to layout and renderer lifecycle. |
| Agent Session `commands.py` | 3,507 lines | Submission, history, lifecycle and persistence coordination remain intertwined. |
| `ShellCompositionWorkspace.tsx` | 3,187 lines | Installed-view consent/custody sits inside general workspace management. |
| Agentic `module.interaction.test.ts` | 9,259 lines | Valuable scenarios depend on one broad mock/harness surface. |

The native guard reports 92 errors: 42 exception-ledger findings, 16 package-width findings, 3 package-shape findings and 31 source-length findings. Some are multiple reports concerning one path; they are not 92 independent product defects. Several frozen exception counts are stale, including Agentic (5,392 recorded versus 5,664 actual), its interaction suite (8,320 versus 9,259), workspace (3,177 versus 3,187), and stable Shell authority (1,063 versus 1,070). Do not repair this by silently increasing budgets.

## Findings

### F1 — High priority: the committed test inventory blocks CI's regression lanes

**Observed.** `.github/workflows/ci.yml:69` validates inventory before running `fast` and `extended`. `tools/test_tiers.py validate` exits 2: 1,076 actual modules versus 983 declared, with 94 missing assignments and one stale assignment. Of the missing assignments, 87 are already tracked and seven belong to the current untracked feature. This is substantially committed drift, not just an unfinished addition from this feature.

`tests/architecture/repository/test_repository_architecture_policy.py:46` also duplicates exact counts and digests, so ordinary inventory maintenance requires synchronized edits in two places. Until reconciled, this CI configuration cannot supply the regression evidence needed for safe structural work. This conclusion follows from local execution and workflow order; remote CI history was not inspected.

**Smallest repair.** Review and classify missing modules, remove the stale assignment, and regenerate the inventory once. Preserve detection of omitted/duplicate/removed modules, digest mismatch and excluded live tests. Replace duplicated snapshot constants only when equivalent synthetic invariant tests remain. Do not reduce coverage to make the manifest pass.

**Proof required.** Inventory validation and focused inventory-policy tests pass; then run each relevant regression lane for subsequent patches. Coverage-policy changes are a separate owner decision.

### F2 — High priority: failure resolution is broader than the operation that recovered

**Reproduced at the reporting adapter and real migrated SQLite store.** In `app/services/operational_failures/fallback.py:114`, the episode scope includes caller, provider, capability, connection type and model, but omits the admitted operation purpose/contract. At line 141 any subsequent successful invocation with that key resolves the captured prior failure.

A `model.embed` request with purpose `retrieval_query` reported `response_invalid`, producing one active failure. A later `retrieval_document` success using the same caller/provider/model reduced the active count to zero. The embedding contract gives these purposes distinct preprocessing semantics; document success is not evidence of query recovery. This can remove an unresolved condition from the global envelope. The reproduction does not assert that a real provider produced these outcomes, and it did not run the full browser/status endpoint.

**Smallest repair.** Have existing typed operation owners supply a bounded, content-free admitted scope and determine which successful operation proves recovery for a failure class. Pass those facts to the existing observer callback; no new package or generic recovery state machine is needed. The generic observer must not invent cross-invocation recovery equivalence. Arbitrary payload hashes or an unvalidated bag of labels would conceal the same ownership problem.

Version changed key derivation. Preserve existing episode IDs, history and receipts. Do not rewrite old broad-key episodes or clear them from narrower successes without retained canonical evidence establishing the original scope. If that evidence is absent, preserve uncertainty.

**Proof required.** Different embedding purposes and model contract profiles cannot resolve one another; valid same-scope recovery still works; captured-revision races remain rejected; old history rebuilds without fabricated resolution; unknown outcomes remain unresolved and are never replayed. Add the regression before changing implementation.

### F3 — Medium priority: architecture checks produce noise and leave structural blind spots

**Observed detector defects.** `tests/support/architecture/import_references.py:18` flags strings beginning `SELECT`, including the literal confirmation prefix `"SELECT "` in OAuth/client-selection UI. Its line-51 check treats every `.execute(` as database execution. The flagged `agent_runs/function_tools/coordinator.py:635` call invokes a worker session whose `app/runtime/agent_run_worker.py:246` implementation pumps subprocess callbacks; it is not SQL.

The application-layout catalog also rejects seven uncataloged modules: Memory's `operation_authority/prepared_pair_snapshot.py`, Agent Tools' `function_tool_selection.py`, Authorizations' `client_setup.py`, `client_setup_effect.py` and `source_observation.py`, Connections' `remote_catalog_runtime_observation.py`, and Plugin Runtime's `mounted_currentness.py`. These failures prove catalog drift; source ownership still needs an individual check before accepting each path.

**Observed scope mismatch.** `tools/architecture_guard.py:496` examines only directories with `__init__.py`, counting Python modules and Python-bearing descendants. It misses pure TypeScript trees and non-Python children. A synthetic Python package containing a Python file plus a TypeScript-bearing child was classified as a one-child leaf. `pyproject.toml:73` uses a 16-child review threshold, while the invoked skill specifies 15 immediate entries. The configured 32-child “hard limit” changes labeling; an exact exception can still permit a larger package.

**Smallest repair.** Add positive and negative detector fixtures before refining SQL detection; establish receiver provenance instead of globally exempting `.execute`. Review catalog additions against actual ownership. Reconcile the repository policy with the skill explicitly: identify legitimate conventions and approved transitions, then enforce the intended cross-language/all-entry rule. Keep the current Python-specific guard honestly labeled until that is done. Do not rename working product operations to appease lexical checks or mass-move files to satisfy counts.

**Proof required.** Real SQLite imports, raw SQL and database execution remain caught; UI confirmation text and the proven worker operation are accepted; directory fixtures cover mixed languages, convention files, breadth and shape. No global limit is relaxed as part of a detector correction.

### F4 — Medium priority: Core CI does not execute Shell regression coverage

**Observed configuration gap.** The sole workflow runs Python/Ruff checks and artifact smoke. There is no Node, TypeScript or Vitest invocation. `tools/release_support/smoke.py:508` does not add frontend validation; `tests/architecture/shell/test_control_boundaries.py:724` checks that an npm script exists, not that the interaction suite passes.

This is not evidence that the Shell is currently broken. It means green Core CI cannot establish preservation of the substantial Shell behavior proposed for extraction.

**Smallest repair.** Establish an explicit Shell typecheck and focused/complete interaction gate, either in a separate job or a linked independently owned pipeline consistent with ADR-126. Decide the intended gate with the owner rather than quietly changing repository qualification policy. Use the existing toolchain and suites.

### F5 — Medium priority: backend extractions retain implicit ownership and shared decisions

**Supported maintenance risks, not reproduced functional failures.**

1. **Agent Sessions.** `commands.py:257` owns acceptance, lifecycle, deletion, artifacts, history and projections. `submission.py:194` takes the whole untyped service, imports `commands`, and accesses its private state/helpers; `commands.py:780` imports submission back. Acceptance still requires understanding both files and unrelated responsibilities. First extract pure bounded-history materialization/graph validation with exact inputs; retain public service entrypoints and transaction ownership. Then replace whole-service access with explicit dependencies. Do not separate atomic message/turn/artifact completion.
2. **Sequential HTTP lane.** `http_challenge_lane.py:105` combines two mixins. `http_challenge_lane_submission.py:57` assumes owner locks, commands, reservations and methods with attribute suppressions. `http_response_construction_release_custody.py:247` checks/mutates the same state, including PREPARED-to-CLAIMED. The preflight limit is duplicated. Make lane state and mutation dependencies explicit and typed, keeping one private owner for transitions and the limit. Preserve the concrete lane identity, one lock, seals, queue ordering, one-use custody and selected/unselected distinctions. Do not introduce a generic kernel machine.
3. **Memory authority.** `memory/operation_authority/authority_checks.py:94` derives immutable grant expectations for retained snapshots, while lines 142 and 175 repeat the observe/recall selection for cold paths. They currently agree. Consolidate only the immutable derivation; preserve path validation, exact participant/plan checks, fresh permission reads and snapshot currentness. This is the smallest initial structural cleanup.

Static import inventory found 865 explicit internal edges among 187 sequential Python files, with a largest strongly connected component of 111 modules. Agent Sessions has a `commands`/`submission` cycle. These counts include function-local and `TYPE_CHECKING` imports; they do not prove initialization failures. Much of the graph implements necessary custody/recovery distinctions under ADR-123/134. Flattening those distinctions into generic dispatch or duck-typed protocols would be a regression.

**Proof required.** Session acceptance idempotency/restart, bounded history, relation conflicts and transaction uncertainty; HTTP reservation/cancellation/terminal settlement/release custody; differential cold/retained Memory expectation cases including revoked grants. Move packages only after ownership seams are explicit and import/worker identities have been checked.

### F6 — Medium priority: Shell controllers combine independent resource lifecycles

**Supported maintenance risks, not reproduced UI failures.**

| Current owner and evidence | Smallest coherent extraction | Behavior to preserve |
| --- | --- | --- |
| Agentic `module.ts:488`, `:941`, `:1721` — artifact caches, reads, PDF cancellation, modal focus and output actions are embedded in the session controller. | View-local artifact presentation owner with typed artifact reads, immutable current-session lookup, view abort, preview DOM and notice callback. Keep attachment selection, profile authority and turn submission in Agentic. | PDF reopen/print reuse; stale image/clipboard completion rejection; modal focus restoration; mismatch download fallback; close during reads; URL revocation. |
| Spatial `module.ts:285`, `:752`, `:3250` — queue/budgets/decoder poisoning are coupled to layout/navigation and renderer updates. | Spatial presentation-media owner receives ordered exact targets and the existing typed resolver; owns admission, deadlines, cancellation and URL lifetime. Keep eligibility/ranking and authority outside. | Two decode pipelines/six previews; byte budget; queue priority; timeout release; invalidation abort; exact replacement/disposal; reader mode and context-loss recovery. |
| `ShellCompositionWorkspace.tsx:258`, `:359`, `:2018`, `:2191` — installed-view catalog/consent/controller custody spans a general workspace closure. | Installed-view lifecycle owner with typed activation/close events. Keep tab focus/order, URL state and durable session mutation in the workspace; retain the existing iframe controller boundary. | No code before exact-release consent; delayed navigation cannot steal focus; transient authority lock preserves custody; safe mode; late mount after close/suspend; changed-release invalidation. |

Do not merge the Agentic preview cache with Spatial's media cache: lifetimes and release policies differ. Preserve `ShellRoot.tsx:86` and `:144` stable workspace commands versus currently available commands, and `stableShellAuthority.ts:123` generation resolution at invocation time. Reconnection must lock the existing workspace rather than remount it.

Move relevant test scenario groups alongside the extracted owner while retaining real-module integration coverage. Splitting a 9,259-line test into files that all use the same broad mock service would retain the coupling. Reuse a typed harness; do not copy large mock builders.

## Supported risks and limits requiring separate follow-up

- **MCP crash window — not experimentally reproduced.** `connections/remote_tool_execution.py:439` publishes operational uncertainty from its exception handler. A process exit after durable dispatch and before this publication could leave retained invocation uncertainty absent from the operational projection. `app/server/features/operational_status.py:225` audits that projection; observed startup reconciliation is relevance-specific. A projection can therefore be internally consistent without proving completeness against all owner journals. Verify using one admitted dispatched/unsettled invocation in a disposable home, reopen through normal composition, and require an exact active uncertainty or Status unavailable, with no provider execution. If confirmed, reconcile only the invocation owner's admitted durable facts and withhold completeness until finished; never replay the effect.
- **Reporting-failure marker — explicit conservative limitation.** No supported clearing/reconciliation path exists for the permanent `operational-status-unavailable` marker. A transient failed report may withhold Normal indefinitely. Treat any future clearing behavior as a proof/reconciliation design question, not a request to delete the marker or weaken uncertainty.
- **Relevance recovery ownership.** `operational_failures/relevance.py` now holds promotion-validity/source-revision rules and reaches into maintenance-owner internals. Keep those rules with the existing relevance owner as this area changes. The shared kernel envelope itself is comparatively small; these observations do not justify expanding it into a recovery framework.
- **Positive boundary evidence.** Selected executable kernel/data-layer/bootstrap/HTTP/plugin import checks and broker-placement checks passed. A separate AST scan of 304 kernel and 128 data-layer files found no forbidden absolute imports in the inspected layer rules. This is limited conformance evidence, not a complete architectural or security pass.

## Repair sequence and preservation gates

| Stage | Deliverable | Gate before proceeding |
| --- | --- | --- |
| 1 | Reconcile test inventory and correct demonstrated detector defects in separate reviewable patches. | Inventory and detector fixtures pass without removing protection or coverage. Record actual module classifications. |
| 2 | Add and fix the failure-scope regression; run the bounded MCP restart experiment. | Scope isolation, same-scope recovery, revision races, old-history replay and no-effect-replay checks pass. Resolve only experimentally supported defects. |
| 3 | Consolidate Memory's immutable grant-expectation derivation. | Cold/retained differential cases and existing currentness/revocation tests pass; fresh authority reads remain. |
| 4 | Extract one owner at a time: Session bounded history, Agentic artifact presentation, Spatial media, installed-view lifecycle. | Relevant existing interaction/integration scenarios pass; add only missing lifecycle race coverage. Compare outputs, durable event behavior and effect counts. |
| 5 | Clarify sequential HTTP lane state ownership, then regroup cohesive packages. | Reservation, cancellation, settlement and one-use custody tests pass; exact class/import identities and worker serialization remain valid. |
| 6 | Enforce the explicitly reconciled structural policy and Shell CI gate; retire reduced exceptions. | No silent budget increases; legitimate conventions documented; gate verifies actual behavior, not script presence. |

Stages 4–5 should be split into small independent changes, not delivered as one refactor. Establish Shell verification before changing Shell owners even if its permanent CI arrangement is finalized later. Re-run only the affected slices during R&D, followed by one disposable integrated rehearsal once they work. Qualification, dependent-repository repins and canonical release artifacts require the separate repository workflow.

The preservation contract for every patch is explicit: keep public capability/HTTP/schema identities, canonical event semantics, existing migration bytes, transaction atomicity, idempotency, exact binding/currentness/seal checks, policy decisions, unknown-effect outcomes, cancellation/resource cleanup, and stable Shell workspace identity. Performance-sensitive cache and queue behavior needs observable budget/admission checks. Reordering imports or moving classes also needs examination of pickling, exact-type comparisons and worker boundaries.

Do not rewrite historical migrations or hashed contract bytes to meet line limits. Do not reduce functionality, remove defensive custody checks, weaken tests, raise exception ceilings, or introduce a new framework to make the repository look smaller. Reduced line counts are a useful result only when ownership and change isolation improve.

These gates reduce regression risk; no audit can promise zero regressions from unimplemented changes. A repair is complete only after its preserved behavior has been observed and its diff reviewed. Existing approved exceptions authorize their bounded scope, not unlimited further growth.

## Executed verification

Commands ran from the repository root unless noted. The audit did not run the full Python regression, Shell typecheck/interaction suite, live providers, browser workflow, or release qualification. Prior feature-rehearsal results are not counted as new audit verification.

1. `.venv/bin/python -B -m unittest tests.architecture.repository.test_architecture_guard -q` — **16 passed** in 0.093 seconds. These validate guard behavior; they do not mean the repository satisfies the guard.
2. `.venv/bin/python -B tools/test_tiers.py validate` — **exit 2**, inventory drift described in F1.
3. The following selected architecture command — **22 tests, 13.139 seconds; three failure reports across two methods; 20 methods passed**. Failures covered the SQL heuristic and layout catalog described in F3.

   ```sh
   .venv/bin/python -B -m unittest tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_use_explicit_package_layout tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli tests.architecture.http.test_surface_hygiene -q
   ```

4. `PYTHONPATH=. .venv/bin/python /tmp/branespace-quality-audit-20260918/measure.py > /tmp/branespace-quality-audit-20260918/measurement.log 2>&1` — **exit 0**. The read-only script used `git archive` for the four historical refs, `git_owned_paths` for current files, physical line counts, all-entry directory counts, TOML ledger parsing, SHA-256 fingerprints, and `tools.architecture_guard.check_repository`. The native report contains **92 errors**, categorized above. Exit 0 denotes successful measurement, not conformance.
5. A disposable Python/SQLite adapter reproduction — **one active query-purpose failure became zero after document-purpose success**, confirming F2. It used `OperationalStatusTests`' migrated temporary fixture, `_capture_invocation`, and valid-shaped `CapabilityInvocationRequestEnvelope` requests. No real provider or user home was involved.
6. `git diff --check` — **passed**. SHA-256 comparison against the starting inventory confirmed all **3,915 previously inventoried files unchanged**, with this report the only new owned path. The report's whitespace, trailing newline and code-fence checks passed; its directory contains nine immediate entries.

Temporary measurement evidence is in `/tmp/branespace-quality-audit-20260918/{measure.py,metrics.json,guard.json,measurement.log}`. The durable findings and measured results are preserved here; temporary files are not an architecture register or canonical release evidence.

### Exact F2 reproduction

The following was executed with exit 0 and printed active counts of 1 and then 0. Cleanup removes only its disposable fixture.

```sh
.venv/bin/python - <<'PY'
from dataclasses import replace
from uuid import uuid4

from branespace.app.services.operational_failures.fallback import _capture_invocation
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from tests.integration.operational_failures.test_status import OperationalStatusTests

OperationalStatusTests.setUpClass()
t = OperationalStatusTests()
t.setUp()
try:
    base = CapabilityInvocationRequestEnvelope(
        invocation_id=uuid4().hex,
        command_name="capability.invoke",
        command_origin="local.cli",
        caller_plugin_id="example.caller",
        capability_name="model.embed",
        requested_provider_id="example.provider",
        selected_provider_id="example.provider",
        selected_provider_plugin_id="example.plugin",
        selected_capability_name="model.embed",
        selected_risk_class="high",
        payload={
            "schema_version": 1,
            "input": [{"type": "text", "text": "x"}],
            "purpose": "retrieval_query",
            "model": {"requested_model_id": "same-model"},
        },
    )
    _capture_invocation(t.home, base)("response_invalid")
    print("query failure active:", t.store.active_count())
    other = replace(
        base,
        invocation_id=uuid4().hex,
        payload=dict(base.payload, purpose="retrieval_document"),
    )
    _capture_invocation(t.home, other)("succeeded")
    print("after independent document-purpose success:", t.store.active_count())
finally:
    t.doCleanups()
    OperationalStatusTests.doClassCleanups()
PY
```
