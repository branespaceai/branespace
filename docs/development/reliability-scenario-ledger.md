# Reliability investigation — 2026-09-23

R&D evidence, not architecture authority or release qualification. Core baseline:
`82fa4f6f214ec9c3d526bb01409b40025b1d0a2a`, initially clean. The
[historical handoff](permissions-upgrades-reliability-handoff.md) supplied seeds;
results below come from current inspection/execution. The initial pass fixed three
defects with four new regression cases. The follow-up section records the later
conversation-growth incident, additional fixes, and the initial coverage gap.

No live home, running user service, paid model, release artifact, compatibility
lock, or canonical qualification evidence was changed. Existing listeners on
5173/5179 and the local model service were excluded. Only disposable homes and
ports 15173/18774 were used. Owned browser tabs and server processes were closed.

## Bounded coverage matrix

Priorities: unintended effects, stale authority, generation integrity, then
recovery and projection ordering. This is selected sequence coverage, not an
exhaustive Cartesian product. A pass establishes the named interface/fixture,
not all providers or production eligibility. Command IDs resolve below.

| ID | Initial state and transition | Expected behavior | Actual result / coverage | Limit |
| --- | --- | --- | --- | --- |
| L1 | Explicit flat/grouped roots; absent/moved paths; duplicate sources; registry changes | Inert discovery; reject path drift/conflicts; exact registry reprobe | Pass B3/B7/B8: explicit roots, symlink escape, missing/moved manifest, registry identity drift/CAS/tombstone | Registry transport deterministic; no live acquisition |
| L2 | Activated release → changed bytes at same version → retry; new version | Block same-release drift; permit exact new activation | Pass B3: staged artifact/event round-trip and repeated drift rejection; real activation/upgrade in R1 | Not every filesystem failure |
| C1 | Saved settings → version-only upgrade → explicit review → stale writer | Preserve values; exact reviewed binding; no implicit grant | Pass B1/R1: copied real 0.1.2→0.1.3 release needs review, fresh maintenance grant, explicit rebuild | No arbitrary migration |
| C2 | Changed schema/selector with old settings | Refuse incompatible binding; preserve values/events | Pass B1; S3 settings/onboarding/profile projections | Automatic schema migration unsupported |
| P1 | Missing/pending → grant → revoke during partial job → restart → regrant/rebuild | Current exact authority before effects/promotion | Pass B2/S1/S2/R1: provider call count unchanged while revoked | Maintenance grants have no timed expiry |
| P2 | Review → target/release/settings/grant drift → stale submit | Reject without work/authority widening | Pass B1/B4/S1; fixed Memory revision conflict classified as uncertain | UI races use deferred promises |
| P3 | Browser presenter expiry; one-tab renewal; self-revoke | No stale authority; other tab survives renewal; proof-gated revoke | Pass B3/B7; live restart retained binding | Expiry/self-revoke via owner/HTTP tests |
| M1 | Provider/model/profile selection; historical data; 4D→8D | Preserve history; exact new authority/space; no incompatible seed | Pass B4/S2/S3/R1: CLI/HTTP presets, onboarding, generic settings, profiles; historic 4D authority/ranking/checkpoint retained | Not every provider/custom plugin view |
| M2 | Text/image/query preprocessing; denied/unmatched contracts | Exact media/space/authority; no silent widening | Pass B2/P2: actual Local Vector image indexing/text search, no image-byte storage, invalid space/material refusal | Deterministic vectors, not model quality |
| I1 | Plan/authorize → partial checkpoint → interruption/restart → lost receipt | Read-only inspect; receipt reconciliation before replay | Pass B1/B2/P1/R1: actual provider partial chunk/receipt/restart | Selected crash points |
| I2 | Unknown outcome → explicit retirement/rebuild | Preserve unknown history; no automatic effect retry | Pass B1/B2/P1; S1 keeps explicit reconciliation for genuinely unconfirmed starts | No provider database rollback recovery |
| I3 | Target drift/revocation → late completion/promotion | Old work cannot publish into new target/authority | Pass B2 currentness suites; R1 dimension change | No remote cancellation guarantee |
| Q1 | Query missing/building/lagging/frozen/promoted index; paging after change | Precise readiness; no query-started maintenance; current authority/generation | Baseline B2 failed 6 subtests; F1 fixed. B5/B6/B7 pass; new lag case and message workflow | No complete paid agent turn |
| U1 | Old read → confirmed start/new refresh → late reply | Late reply cannot overwrite newer state | Two failing regressions fixed; S1 passes | Deterministic scheduling |
| U2 | Profile/semantic read stale/canceled/failed → retry | Preserve draft/selection; retry read only | Pass S2 profile/catalog/loading/selection/authorization and semantic workspace | Custom selectors outside tested surfaces |
| U3 | Permissions/Health/Operational/indexing/conversation projections | Distinct scopes; actionable causes; no fabricated unknown/healthy state | S1–S4; browser: 2 authorized sources, 18 Health checks pass, 0 operational issues, 2 indexes Complete; optional setup remains incomplete | Not all simultaneous outage permutations |
| B1 | Unpaired origin → pairing → reload/bookmark/two tabs → Core down/up | Locked before pairing; saved session retained; commands pause/renew | Live R2 pass; B3/B7/S2 cover expiry/revocation/stale responses | No production build/browser matrix qualification |
| R1 | Actual plugin lifecycle/settings/HTTP/storage/maintenance sequence | Compatibility via normal owners, no state repair | R1 passes: 2 ready indexes, 5 deterministic embedding calls through upgrade/dimension change | Script composition restart; real process restart in R2 |

## Concrete defects and safe failure evidence

**F1 — Unavailable indexes falsely claimed an unknown effect.** Baseline returned
HTTP 423 rather than 503 in six subtests of two existing attention tests. Detail:
“A previous indexing request has an unconfirmed outcome.” There was no unknown
effect for the missing index or unrelated authority/corpus. The host-local query
fallback now selects `RANKING_UNAVAILABLE`; actual frozen/unknown records retain
their separate attention path and live builds remain pending. New regression
advances canonical corpus after promotion and verifies unavailable read-only
responses and unchanged promoted recovery state. B5/B6 pass.

**F2 — Late indexing reads overwrote newer state.** Deferred responses produced
`old-job` after confirmed `new-job`, and `permission_needed` after a newer refresh
was requested. Only owner/authority generation had been guarded. A refresh now
immediately invalidates older reads and coalesces queued refreshes; a start
invalidates pre-command reads. Snapshot/error application checks read revision.
Both failing cases pass in S1, without duplicate start effects. Existing dialog,
controls, progress and authority generation behavior are preserved.

**F3 — Definite Memory conflict was treated as uncertain.** Owner response
`resultState: revision_conflict` without a job was treated as unconfirmed, retaining
the obsolete request for reconciliation. It now follows the HTTP 409 fresh-review
path, clears the pending attempt, and requests review. New regression asserts
empty uncertainty, fresh-review guidance, and one start call. Genuine unknown
results retain explicit reconciliation. S1/B4 pass.

No fix moves plugin behavior into Core, weakens authorization, implicitly binds
settings, changes durable contracts or retries uncertain effects.

## Exact verification commands and results

Commands ran from the Core root. Temporary logs used
`/tmp/branespace-reliability-*.log`; the safe failure excerpts above and executable
regressions retain durable evidence. Times describe this run. Overlapping runs
are not unique-test totals.

**B1:** Existing upgrade/reindex baseline, 10 passed, 24.697s.

```sh
.venv/bin/python -m unittest tests.integration.extensions.settings.test_plugin_settings_release_review tests.integration.relevance.maintenance.test_reindex -v
```

**B2:** Risk-focused backend baseline, 42 tests, 375.928s; six failing subtests,
all F1 in `test_indexing_attention_http`. Other modules passed. After the one-line
fix reran the affected module (B5) and new regression (B6), not the whole batch.

```sh
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_authorization tests.integration.relevance.maintenance.test_generation_currentness tests.integration.relevance.maintenance.test_projection_route_currentness tests.integration.relevance.maintenance.test_indexing_attention_http tests.integration.substrate.operational_failures.test_index_rebuild tests.integration.relevance.context.test_multimodal_embedding tests.integration.models.embedding.test_embedding_dispatch_checkpoint -v
```

**B3:** Discovery, registry, exact runtime and browser HTTP, 45 passed, 234.213s.

```sh
.venv/bin/python -m unittest tests.contract.extensions.catalogs.discovery.test_grouped_plugin_sources tests.integration.extensions.registry_sources.test_plugin_registry_source_services tests.integration.extensions.lifecycle.test_plugin_activation_runtime_artifacts tests.integration.governance.authority.test_http_local_shell_browser_bindings -v
```

**B4:** CLI/HTTP selection and Memory in-flight drift, 8 passed, 35.455s.

```sh
.venv/bin/python -m unittest tests.integration.models.embedding.test_cli_model_embedding_target_presets tests.integration.models.embedding.test_http_model_embedding_target_presets tests.integration.memory.revectorization_lifecycle.test_memory_revectorization_start_commands.MemoryRevectorizationStartCommandTests.test_settings_and_child_grant_drift_fail_inside_the_creation_uow -v
```

**B5:** Corrected attention HTTP cases, 7 passed, 13.503s, before the new eighth
(lag) case was added and run in B6.

```sh
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_indexing_attention_http -v
```

**B6:** New lag regression and architecture boundaries, 59 passed, 44.120s.

```sh
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_indexing_attention_http.IndexingAttentionHttpTests.test_lag_without_a_build_does_not_invent_an_uncertain_effect tests.architecture.repository.test_import_and_core_boundaries tests.architecture.shell.test_contract_boundaries tests.architecture.plugins.test_runtime_activation_boundaries -v
```

**B7:** Expiry/tabs, lifecycle transitions and conversation relevance, 17 passed,
62.664s.

```sh
.venv/bin/python -m unittest tests.integration.governance.authority.test_local_shell_browser_binding_coordinator.LocalShellBrowserBindingCoordinatorTests.test_expired_pairing_and_renewal_readbacks_never_return_stale_authority tests.integration.governance.authority.test_local_shell_browser_binding_coordinator.LocalShellBrowserBindingCoordinatorTests.test_same_page_renewal_replaces_its_presenter_without_retiring_another_tab tests.integration.governance.authority.test_local_shell_browser_binding_coordinator.LocalShellBrowserBindingCoordinatorTests.test_repeated_bookmark_opens_do_not_exhaust_browser_authority tests.integration.governance.authority.test_local_shell_browser_binding_coordinator.LocalShellBrowserBindingCoordinatorTests.test_pair_inventory_and_self_revocation_are_binding_proof_gated tests.integration.extensions.lifecycle.test_plugin_lifecycle_service tests.integration.relevance.context.test_message_workflow -v
```

**B8:** Activation preflight, including absent/moved paths, 17 passed, 0.001s
(owner tests with deterministic catalogs).

```sh
.venv/bin/python -m unittest tests.integration.extensions.lifecycle.test_plugin_activation_preflight -v
```

**P1/P2:** Actual Local Vector provider, 35 recovery tests passed (0.782s) and
3 multimodal tests passed (0.035s). Sibling sources were read, not edited.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace:/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector .venv/bin/python -m unittest discover -s ../branespace_plugins/relevance.local_vector/tests -p 'test_projection_lifecycle.py' -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace:/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector .venv/bin/python -m unittest discover -s ../branespace_plugins/relevance.local_vector/tests -p 'test_multimodal_index.py' -v
```

**S1:** Indexing/Memory, 2 files, 16 tests passed, 2.08s. Before fixes: indexing
8 passed/2 failed (F2); Memory 5 passed/1 failed (F3).

```sh
npm --prefix shell/web run test:interaction -- src/host/indexing
```

**S2:** Authority/runtime/profiles/semantic/Operational/Permissions, 15 files,
170 tests passed, 3.41s. The original Health filter matched no file; S4 covers it.

```sh
npm --prefix shell/web run test:interaction -- src/bridge/authority src/host/system/plugins/pluginRuntimeReconciliation.test.ts src/host/operational src/host/system/health src/modules/agentic/profiles src/modules/agentic/semantic/workspaceNeighborhood.interaction.test.ts src/host/permissions/SystemRelevancePermissionsPanel.interaction.test.tsx
```

**S3:** Onboarding/module settings/contract profiles, 7 files, 93 tests passed,
3.35s.

```sh
npm --prefix shell/web run test:interaction -- src/host/onboarding src/host/system/modules/ModuleSettingsForm.interaction.test.tsx src/host/system/profiles/catalog/ContractProfilesPanel.interaction.test.tsx
```

**S4:** Health, 1 file, 9 tests passed, 1.49s.

```sh
npm --prefix shell/web run test:interaction -- src/host/system/status/SystemHealthPanel.interaction.test.tsx
```

**Static:** TypeScript passed (exit 0); Ruff check passed; all three changed Python
files already formatted. Final diff check passed; both ledger links resolve.
Review found only two production files changed, four regression cases, this ledger
and the rehearsal driver. No package-boundary, permission or release-file changes.
Changed source files remain below 1,000 lines; affected directories stay within
the 15-entry structural limit.

```sh
npm --prefix shell/web run typecheck
.venv/bin/ruff check branespace/app/services/relevance/query/preparation.py tests/integration/relevance/maintenance/test_indexing_attention_http.py tools/development/reliability_rehearsal.py
.venv/bin/ruff format --check branespace/app/services/relevance/query/preparation.py tests/integration/relevance/maintenance/test_indexing_attention_http.py tools/development/reliability_rehearsal.py
git diff --check
```

## Disposable integrated rehearsal

**R1:** [reliability_rehearsal.py](../../tools/development/reliability_rehearsal.py)
copies explicit source plugins into a fresh temporary home/catalog; uses normal
install/enable/activate/settings operations and actual HTTP endpoints; drives at
most 30 maintenance transitions per phase; cleans up by default.

```sh
.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins
```

Actual sources: Core Conversations 0.2.4, Simple CRM 0.4.0, Local Vector Relevance
0.1.2. CRM HEAD `a6b97d1604ea66b5d5c59a372cb35347f8f5b667` was clean. Vector HEAD
`2e1ee202f59cb7c81ed7fd57ad384280b9559cec` had existing user modifications,
including maintenance/multimodal work: evidence applies to that current working
tree, not the clean commit. Original trees were not edited. Upgrade/model changes
occurred only in copies, followed by normal activation. The substituted provider
is a deterministic unit-L2 embedding fixture. Token issuance is controlled within
the driver; normal command verification remains active.

Seven phases passed: normal lifecycle/settings; zero calls during unauthorized
inspection; historical CRM record indexing/promotion; composition restart without
calls; partial rebuild/revoke/restart without further embedding and explicit
recovery; real version upgrade preserving settings with explicit review/grant/
rebuild; new 8D model generation with no 4D seed and unchanged historic authority,
ranking and checkpoint. Final output: 2 indexes, 5 deterministic embedding calls.
Old lifecycle status may legitimately retire after promotion; immutable data
assertions exclude lifecycle status.

Harness corrections also confirmed refusals: actual vector plugin rejects the
fixture's original unnormalized space; a shared model grant invalidates another
source's old review; versions must be numeric. The driver declares unit-L2 before
activation, refreshes review after grants, and uses numeric versions. These are
fixture corrections, not product defects or authority bypasses.

**R2:** Retained initial 4D fixture, isolated actual Core and Vite:

```sh
BRANESPACE_API_TARGET=http://127.0.0.1:18774 npm --prefix shell/web run dev -- --port 15173 --strictPort
.venv/bin/branespace serve --home /tmp/branespace-reliability-browser/.branespace --plugin-source-root /tmp/branespace-reliability-browser/plugins --host 127.0.0.1 --port 18774 --shell-url http://127.0.0.1:15173/
```

CUA browser observations: unpaired origin locked commands; trusted launch paired;
reload and second bookmarked tab kept the saved session. Stopping only disposable
Core PID 1974 produced “Commands paused · reconnecting.” Restart as PID 2750
recovered the open tab automatically and the tab reloaded while down; both kept
the session without another handoff. Permissions showed two authorized sources;
Operational status had no unresolved failures; Health passed 18 checks. The
conversation correctly required a profile in this minimal fixture. Local Vector
module's existing Reindex dialog showed both sources Complete. Explicit Reindex
now used the real background worker, progressed through Finalizing and returned
both to Complete. Dialog/table presentation was visually inspected.

Owned final Core PID 2750 and Vite PID 2000 were stopped; both ports had no
listeners afterward. The private launch log and disposable browser home were
removed (including the home's read-only staged artifacts). No credentials,
handoff tokens or database snapshots are retained in this repository. To repeat,
`--work-dir NEW_PATH` retains a fresh
fixture; the final driver now retains its final 8D stage rather than initial 4D.

## Remaining limits and decisions

- No architecture decision is needed: fixes enforce existing owner result,
  exact authority and projection-currentness semantics.
- Persistent maintenance grants support revocation, not timed expiry. Browser
  expiry is supported and tested separately.
- Remote registry acquisition, automatic schema migration, implicit multimodal
  widening, provider database rollback recovery and automatic uncertain replay
  are not asserted as supported. Authority-local indexes retain provider-owned
  maintenance; Core must not invent host Jobs for them.
- No live/cloud/paid model, complete real agent inference turn, production Shell
  build, exhaustive repository suite, release qualification, compatibility-lock
  regeneration or release repinning ran. Registry network faults, profile races
  and model errors use deterministic fixtures; actual supported source/index
  plugins were exercised separately and together.
- This ledger establishes the selected sequences only. More providers/deployed
  versions remain future qualification work, subject to its explicit entry gate.

## Follow-up: conversation growth and blinking warnings

The next live report invalidated the first pass's confidence in ongoing
conversation indexing. That pass exercised historical CRM data and an empty
conversation source, not new turns arriving while a shadow generation was being
built. Its individual passes remain evidence for their named scenarios only.
The follow-up starts from Core `ada1b0fb` (the committed first pass), initially
clean, and the already modified Local Vector source working tree.

Read-only inspection of the reported live state found a building provider
generation targeting revision 6 while Core had opened an apply for revision 7
and coalesced its target to 8. That apply had no provider reservation and no
corresponding model dispatch. No message bodies, credentials, live snapshots or
private identifiers are included here. The live home and services were not
modified or restarted.

| ID | Sequence and expectation | Reproduced result | Correction / regression |
| --- | --- | --- | --- |
| F4 | Seed/build → newer canonical mutations → apply; exact recovery must still work | Actual Local Vector rejected both the newer target and its content-free receipt lookup | Provider distinguishes stable generation coordinates from the monotonic target watermark; permits advance only on a matching building generation without unsettled operations. Five regressions cover apply/seed, old receipt, no-dispatch recovery, rewind/scope tamper and unresolved dispatch |
| F5 | Canonical output arrives during document embedding; settle its exact completed receipt | Rehearsal failed with `relevance.maintenance.provider_outcome_unresolved` despite a completed provider response | Core keeps authority/route/operation checks after receipt validation, permits source growth, then coalesces in the existing settlement owner. New currentness regression also proves an obsolete target still cannot start dispatch |
| F6 | Output arrives during finalize, or lost finalize response is recovered after target advances | Core tried applying into the provider's already finalized generation; actual plugin refused and reported unresolved outcome | Core invalidates the overtaken finalized shadow before further apply/promotion. Its receipt remains settled; a successor uses normal generation custody. Corrected recovery regression and real-plugin interleaving rehearsal pass |
| F7 | Active turn → late semantic reply; warning → refresh/reconnect/tab switch → result | Active turns launched optional reads; known warnings vanished at refresh/degrade/release and returned on failure | Defer optional conversation/record reads while a turn is active; reject late replies. Keep known problems and the same notice/actions until a result proves recovery. Reconnect regressions failed for all three problem classes before the correction |

Ownership remains unchanged. Local Vector owns its private generation mutation;
Core owns bounded operation settlement and promotion; Shell owns presentation.
No grant was weakened, arbitrary settings rebound, unknown outcome erased, or
uncertain effect automatically replayed. Local Vector's source version is now
**0.1.3**, preserving immutable activated release identity. Source edits are not
live activation. Four narrowly scoped sibling files were changed after checking
their original hashes; pre-existing edits were preserved.

### Follow-up verification

Commands ran from the Core root, in R&D mode. Safe temporary logs are named
`/tmp/branespace-{coalescing,finalization,settlement,semantic,plugin,integrated}-*`.
The failure observations above and executable regression cases retain the useful
evidence. Some early rehearsal runs stopped on fixture API/DTO mistakes; these
were corrected without changing production contracts.

**F-Core:** 28 tests passed in 328.958s, including new receipt/currentness coverage,
revocation/recovery and changed finalization expectations. The finalization
regression failed before the change (`APPLIED` rather than `INVALIDATED`).

```sh
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_generation_currentness tests.integration.relevance.maintenance.test_service
```

**F-Plugin:** 57 tests passed in 0.956s against the actual sibling sources,
including the five new cases, recovery quarantine, retirement and registration.
The initial plugin-only reproduction failed on apply and receipt lookup when the
target advanced; no paid model or network model was used.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector:/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector/tests .venv/bin/python -m unittest test_dispatch_checkpoint test_projection_lifecycle test_operator_retirement test_contract_and_registration
```

**F-Shell:** 12 files, 81 tests passed in 3.25s; TypeScript passed (exit 0).
Focused interaction coverage includes
queued/running/cancellation-requested turns, late failures, shared read-lane
ordering, persistent notice DOM, reconnect, indexing and explicit retry.
One pre-existing record integration assertion referred to obsolete notice copy;
it now checks the already established current wording.

```sh
npm --prefix shell/web run test:interaction -- src/modules/agentic/semantic src/modules/spatial/records/domainRecordSpatial.integration.test.ts src/modules/spatial/workspace/module.interaction.test.ts src/host/indexing
npm --prefix shell/web run typecheck
```

**F-Architecture:** 58 tests passed in 27.852s.

```sh
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries tests.architecture.shell.test_contract_boundaries tests.architecture.plugins.test_runtime_activation_boundaries
```

**F-Integrated:** All nine phases passed, ending with 2 ready indexes and 13
deterministic embedding calls. Uses real Local Vector, CRM and Conversations
plugins, normal installation/activation/settings/grants and HTTP, and canonical
session lifecycle with deterministic run facts. Added five conversation turns,
source advance after seed, during embedding and during finalization. A deliberately
failed pre-dispatch operation survives a version upgrade as frozen uncertainty;
explicit HTTP retirement and rebuild preserve that historical record, make no
model call during retirement, and restore normal Operational status. The retained
4D records remain unchanged after the final 8D rebuild.

```sh
.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins --work-dir /tmp/branespace-reliability-verified
```

**F-Browser:** A second disposable home, retained at the frozen pre-dispatch stage,
was served on isolated ports. Through Chrome/CUA: pair the browser; inspect the
unconfirmed outcome; confirm “Discard unfinished index and rebuild…”; observe
“No unresolved observed failures”; open Reindex and confirm “Reindex now”; observe
both sources Complete. Review/authorize the exact local conversation and CRM
query routes through Permissions; the related-item warning then clears, and the
actual CRM record appears. Canonical five-exchange history is preserved.

```sh
.venv/bin/branespace serve --home /tmp/branespace-reliability-followup/.branespace --plugin-source-root /tmp/branespace-reliability-followup/plugins --host 127.0.0.1 --port 18874 --shell-url http://127.0.0.1:15273/
BRANESPACE_API_TARGET=http://127.0.0.1:18874 npm --prefix shell/web run dev -- --port 15273 --strictPort
```

Both bookmarked tabs retained all five exchanges after reload and an actual
Core process restart. Read authorization survived pairing renewal; the CRM record
returned. One concurrent cold/reconnect read produced a transient HTTP 503 and a
stable “Try again” notice. Explicit retry recovered without another index build.
The original response body was not retained; its exact cause is **not established**.
A later diagnostic run logged eleven accepted provider responses and both tabs
ended without read alerts. Current query lanes deliberately permit only one
active provider attempt and do not automatically retry; this remains a bounded
multi-tab diagnostic gap, not evidence that all read failures are eliminated.

Owned Core processes 24164, its restart, and diagnostic process 26788 were stopped;
the Vite process and the one-use pairing redirect were also stopped. Both browser
tabs were closed; ports 18874, 18875 and 15273 had no listeners afterward. Temporary
homes/catalogs and private launch logs were removed. Safe test failure logs remain
outside the repository; no pairing credentials are retained as evidence.

**F-Static:** Ruff check/format, TypeScript and final `git diff --check` passed.

```sh
.venv/bin/ruff check branespace/app/services/relevance/maintenance/{service,worker_protocol}.py tests/integration/relevance/maintenance/{test_generation_currentness,test_service}.py tools/development/reliability_rehearsal.py
.venv/bin/ruff format --check branespace/app/services/relevance/maintenance/{service,worker_protocol}.py tests/integration/relevance/maintenance/{test_generation_currentness,test_service}.py tools/development/reliability_rehearsal.py
.venv/bin/ruff check --no-cache ../branespace_plugins/relevance.local_vector/relevance_local_vector/maintenance.py ../branespace_plugins/relevance.local_vector/tests/test_dispatch_checkpoint.py
.venv/bin/ruff format --check --no-cache ../branespace_plugins/relevance.local_vector/relevance_local_vector/maintenance.py ../branespace_plugins/relevance.local_vector/tests/test_dispatch_checkpoint.py
git diff --check
```

Before the separately approved rollout below, no full agent-model inference,
live rollout, paid calls, exhaustive suite, release
artifact rebuild, repinning or qualification was performed. Canonical run facts
are a deterministic fixture; they establish indexing compatibility with durable
conversation growth, not arbitrary agent/model behavior. The minimal browser
fixture legitimately has an unavailable inference profile and incomplete optional
onboarding. Existing sibling structural violations (including its >1,000-line
store and projection test file) were not grown or reorganized. Changed source
files stay at or below 1,000 lines; no new source directory entries were added.

## Approved development rollout and monitor lifecycle follow-up

The user explicitly approved activating Local Vector 0.1.3 in
`/Users/ivansivak/.branespace-dev`, restarting its Core, reviewing preserved
settings and exact permissions, and retiring/rebuilding the stuck index using
the existing local Ollama model. This remained R&D, not release qualification.
No conversation turn was running or queued before the restart.

| Scenario | Expected | Actual and evidence | Coverage / limit |
| --- | --- | --- | --- |
| Normal 0.1.2 → 0.1.3 lifecycle | Stage the new exact release, explicitly review saved settings, then load it on restart | Install, enable and activate succeeded; manifest `sha256:24aab79ab067ec1f98340610e517ddc919dbf8e31e055e2bf60657b8b6e75339`, runtime `sha256:6c22cdf7f1f3516ce924602e91fa22a128bf0e3b67fde4d76161905f1bd2302d` | Normal CLI; Core PID 5581 stopped gracefully, replacement PID 33250 listens on 8774; existing Vite PID 5563 retained |
| Preserve settings and history | No model change, arbitrary settings rebind, or conversation mutation | Exact old settings revision checked; unchanged `nomic-embed-text-v2-moe:latest` / `ai.branespace.provider.ollama.embedding`, endpoint `http://127.0.0.1:11434`; all four turn states and input/output message IDs unchanged | Application settings owner and read-only data-layer stores; no message bodies in evidence |
| Retire old uncertainty | Preserve the original failed operation and checkpoint; record explicit retirement separately | Web Shell Operational status → “Discard unfinished index and rebuild…” → confirmation; recovery completed, unresolved failures 0; retirement event `66b07c04-e4d4-4d36-808c-ffb4097ddb93` | Original job `6ab5fff2-778b-4d8f-a5a0-ca773e38c02d` remains `outcome_unknown`, with identical checkpoint and in-flight operation |
| Authorize and rebuild | Exact source/release/model authority, then one explicit rebuild | Permissions confirmed same-device semantic indexing and current-conversation relevance; Reindex now once; job `e5af5ca4-c62c-4a3f-bcd4-596ecf169694` promoted, 8/8 source updates, complete, no in-flight operation | Actual local Ollama embedding completed at `2026-09-23T14:55:02.682Z`; no paid model inference |
| Ordinary workspace updates during index review | Preserve pending status read, uncertainty and open review while eligibility stays true | **New reproduced defect:** a broad workspace signal retriggered the controller effect, cancelled status reads and restarted catalog inspection. Regression failed on an unexpectedly aborted signal before the fix | Memoize the derived enabled boolean; still reset/cancel on a real eligibility change. Focused regression covers pending read, session switch, busy state, open review and safe-mode transition |
| Reload after monitor fix | Pairing renewal, profile loading and semantic reads settle without warning | Instrumented real Chrome reload: no failed/aborted requests in the 16-second capture; required profile reads returned 200; one paged semantic query returned 200 in 6.539s; profile Ready, no semantic notice | Earlier reloads showed profile-read timeouts and one semantic HTTP 503. The monitor reset is proven; the original 503 body was unavailable, so its exact cause is not claimed. One explicit query retry returned 200 |
| Health versus Operational status | Keep installation validation separate from recovered operational incidents | Health shows Operational status (0 issues); runtime-loaded plugins, permissions, database and event ledger checks pass. Activation preflight still reports missing source for System Runtime Probe | This is the intentional validation fixture named in the handoff; it was neither removed nor suppressed |

Exact lifecycle commands (each exit 0):

```sh
.venv/bin/python -m branespace plugins install ai.branespace.relevance.local_vector --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
.venv/bin/python -m branespace plugins enable ai.branespace.relevance.local_vector --home /Users/ivansivak/.branespace-dev
.venv/bin/python -m branespace plugins activate ai.branespace.relevance.local_vector --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
.venv/bin/python -m branespace serve --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins --host 127.0.0.1 --port 8774 --shell-url http://127.0.0.1:5173/
```

Settings were explicitly replaced through `replace_plugin_settings` with the
unchanged saved document, `LOCAL_CLI_COMMAND_ORIGIN`, and expected revision
`e628b9a6-406f-4ecb-bc1c-5beaab456f0d`. The new revision is
`2aec4bc6-2557-499e-9455-0098eea54c4a`. Retirement, grants and reindex used the
ordinary paired Web Shell controls, including their exact-scope confirmations.

Monitor reproduction and verification:

```sh
npm --prefix shell/web run test:interaction -- src/host/indexing/IndexingDialog.interaction.test.tsx -t 'workspace updates preserve'
npm --prefix shell/web run test:interaction -- src/host/indexing src/host/workspace/composition/WorkspaceSemanticNavigation.interaction.test.tsx
npm --prefix shell/web run typecheck
.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins
```

The first command failed before the fix (the pending read's signal was aborted).
After the fix, all 23 focused tests in three files passed in 3.63s and TypeScript
passed. The regression was then strengthened to retain a lost-start uncertainty
across a busy-state update and prove the start is not repeated; that exact test
passed in 1.44s (10 unrelated tests skipped). The complete disposable rehearsal
was repeated after the final behavioral Shell
change: all nine phases passed, two ready indexes, 13 deterministic embedding
calls, and its temporary home/catalog were automatically removed. No exhaustive
suite, release artifact build or compatibility repin was repeated.

This live home has one conversation and no other eligible conversation
candidates. Successful semantic reads therefore legitimately return no related
conversation cards; this rollout does not establish a new nonempty cross-session
ranking case. The earlier disposable multi-source rehearsal covers that path.

Final read-only verification again confirmed the unchanged settings and four
turns, intact original unknown checkpoint, exact retirement proof, promoted 8/8
replacement and zero unresolved failures. The temporary pre-rollout snapshot was
removed; the replacement Core remains running as requested. Its private process
log has the one-use launch URL redacted in place, and its PID is retained alongside
it. The inspection browser tab was closed. `git diff --check` passed. The retained
503 diagnostic limit above and the deliberate Runtime Probe installation check
remain explicit; neither was converted into a claim of full health or exhaustive
coverage.

A subsequent Vite refresh reproduced the intermittent semantic HTTP 503 even
after the monitor fix; its warning remained stable with an explicit Try again
action. A fresh paired browser tab then returned HTTP 200 for the same semantic
endpoint, profile Ready and no semantic notice, without another index build or
model-setting change. Thus the monitor cancellation defect is fixed, but **the
intermittent semantic-read 503 is still unresolved**. The successful reload does
not establish its cause or eliminate it. Both diagnostic tabs were closed.

### Remaining 503: confirmed query admission collision (2026-09-23)

R&D follow-up resolves the gap recorded immediately above. The active message
endpoint uses `ProductionRelevanceQueryService`, not the historical lexical
provider lane. The durable store permits one prepared/in-flight query per exact
route. An overlapping reload, browser tab, or record-federation read collided
with that constraint before its own provider dispatch. Preparation erased the
specific cause into `relevance.preparation_unavailable`; HTTP then returned
generic 503 and the Shell retained a failure for an ordinary busy route.
Read-only inspection of the live home's recent query metadata showed successful
operations around the earlier failures, consistent with the rejected second
operation never being created. No live settings, releases, or services were
changed in this follow-up.

The disposable reproduction held the first actual Local Vector query immediately
after durable nonce consumption. The second message HTTP request produced:

```text
before: active-route conflict -> preparation_unavailable -> HTTP 503
first request: HTTP 200, empty (one conversation, no cross-session candidates)
after settlement: identical read -> HTTP 200, empty
```

The fix keeps the unique route constraint and all exact authority checks. A
targeted SQLite conflict clause now identifies only that admission refusal;
unrelated integrity errors and custody failures remain failures. Application
preparation exposes `relevance.query_busy`. The message adapter returns HTTP 429
with that exact safe code and `Retry-After: 2` only before a request is constructed.
Federation does so only when **every enabled lane** was refused before dispatch;
an accepted/failed mixture remains an explicit partial result. There is no
automatic replay of a partly completed federation.

Both Shell readers recognize only the allowlisted code together with HTTP 429.
Their view owners keep the existing refreshing presentation and make at most
three further admission attempts, two seconds apart. Sequence, active-view,
disposal, operation-owner and abort checks prevent stale retries. Exhaustion
becomes an actionable failure. Missing permissions, generic 429/503, uncertain
indexing, lost responses and provider timeouts never enter this retry path.
No ranking algorithm, settings binding, permission scope, durable lifecycle or
release identity was relaxed or moved across ownership boundaries.

| Scenario | Expected and actual result | Evidence / regression |
| --- | --- | --- |
| Same route already prepared or in flight | Reject before dispatch, retain the existing operation exactly, return 429/no-store/2s | Store test and both real HTTP adapter/preparation tests |
| Other database constraint or custody conflict | Ordinary failure; no invitation to repeat | Duplicate identity and injected custody-conflict tests |
| Busy route plus accepted federation contribution | Preserve partial results, no whole-federation retry | HTTP aggregation regression |
| Active Shell read is briefly refused | Remain refreshing, no failure notice, recover without user action | Message/record controller regressions and real browser trace |
| Repeated refusal, view release, disposal, permission failure, lost response | Three deferrals maximum; obsolete requests stop; uncertain/denied reads are not repeated | Focused Shell regressions |
| Two bookmarked tabs reload while a real query is held for five seconds | One tab receives 429 at 3.891s, 6.453s and 8.731s, then 200 at 12.397s; both message and federation reads recover | Chrome, real Core 18774/Shell 5176, actual Vector/CRM/Conversations plugins; 108 sampled UI states, no visible semantic notice; both current |
| Restart disposable Core, reload both existing tabs without a launch link | Saved browser binding reconnects; one 429 recovers to 200; both current with no sampled semantic notice | Real browser/network trace after restart, final source |
| Full disposable lifecycle rehearsal followed by overlapping queries | Ten phases pass; two ready indexes, 13 deterministic embedding calls, no unresolved operational failures | Updated `tools/development/reliability_rehearsal.py` |

Exact focused verification:

```sh
.venv/bin/python -m unittest tests.integration.relevance.federation.test_query_operations_sqlite tests.integration.relevance.maintenance.test_indexing_attention_http
npm --prefix shell/web run test:interaction -- src/bridge/relevance/spatialSemanticNeighborhoodClient.test.ts src/bridge/relevance/relevanceSemanticRecordClient.test.ts src/modules/agentic/semantic/neighborhood.test.ts src/modules/spatial/records/neighborhood.test.ts
npm --prefix shell/web run typecheck
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_invocations.RelevanceQueryInvocationTests.test_deadline_timeout_leaves_lane_busy_until_the_single_dispatch_settles tests.unit.app.services.relevance.test_invocations.RelevanceQueryInvocationTests.test_post_dispatch_revocation_and_invalid_response_are_not_exposed tests.architecture.http.test_surface_hygiene tests.architecture.http.test_route_guard_patterns tests.architecture.shell.test_contract_boundaries
.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_indexing_attention_http.IndexingAttentionHttpTests.test_occupied_query_route_is_retryable_only_before_dispatch
.venv/bin/ruff check branespace/app/services/relevance/query branespace/app/server/features/relevance_federation/composition.py branespace/app/server/features/spatial_semantic_neighborhoods/relevance.py branespace/data_layer/sqlite/relevance/queries/store.py branespace/surfaces/http/features/relevance/spatial_semantic_neighborhoods branespace/surfaces/http/features/relevance/relevance_federation tests/integration/relevance/federation/test_query_operations_sqlite.py tests/integration/relevance/maintenance/test_indexing_attention_http.py tools/development/reliability_rehearsal.py
git diff --check
```

Results: 14 backend tests passed in 72.671s; 68 Shell tests in four files passed
in 1.38s; TypeScript passed; 28 targeted invocation/architecture tests passed in
4.580s; the integrated rehearsal passed. The last HTTP test was rerun after the
adapter's explicit state/request proof guard was added. Ruff and diff whitespace
checks passed; that final HTTP test passed in 12.189s. Safe local logs use
`/tmp/branespace-query-gap-*.log`, including
the before/after reproduction, focused tests, integrated rehearsal and browser
Core trace. No message bodies, credentials or launch codes are in that trace.
Sanitized browser timing and cleanup facts are retained in
`/tmp/branespace-query-gap-browser-evidence.json`.

Review covered admission proof, uncertain outcomes, partial federation, stale
async ownership, bounded retries and package boundaries. Changed directories
remain within 15 entries and changed source files within 1,000 lines (query
preparation is 998). The disposable browser tabs and all started Core/Shell
processes were closed/stopped. The temporary browser home/catalog was removed.
The live Core still needs an explicitly authorized restart to load this backend
fix; this is implemented and disposable-verified, not a claim of live rollout or
release qualification. No exhaustive suite, paid model call, release build,
compatibility repin, or unbounded concurrency guarantee is included.

### Persisted indexing incident after proved abort and successful successor (2026-09-23)

R&D follow-up to a new report after the operator restarted Core. Read-only
inspection found one active incident, `6f60f825-26a7-4ada-a12e-1dca37e33a55`.
Job `d0b38581-9fbb-4fca-acf4-a01ef08fbe5a` stopped at indexed revision 8,
target 9. Its exact recovery persisted `not_committed` and invalidated it.
Successor `0c349288-bf00-404d-8fa7-0ed19e28408d` subsequently promoted complete
revision 10. Nevertheless, the incident retained `outcome_unknown`, diagnostic
`indexing_failed`, and no recovery actions. This was not evidence of missing
authorization: the successor had already completed under existing authority.
No live process, permission, setting, release, or durable record was changed.

The concrete defect was in the operational projection's owner-side settlement:
the generic envelope conservatively preserves uncertainty, while the relevance
owner accepted promotion only by the original Job as resolution. It did not
combine that Job's independently validated abort proof with current successor
availability. Startup imported uncertainty but did not reconcile this already
settled case. Earlier coverage exercised output during embedding/finalization,
but missed pre-dispatch interruption followed by a different promoted Job and
the resulting operational incident.

The corrected owner verifies every Job represented by uncertain observations
in the episode's canonical history. A different Job requires its exact retained
`not_committed` proof and invalidated lifecycle. A current complete promotion
and unchanged captured failure revision are also required. Abort and canonical
promotion metadata are rechecked inside the resolution transaction. The
resolution digest binds the promotion and all earlier abort proofs; historical
observations and terminal Job records remain unchanged. A narrow startup pass
uses these same proofs without acquiring work or calling a provider. Generic
kernel uncertainty rules and source/permission/dispatch fences are unchanged.

| Scenario | Actual result and regression evidence |
| --- | --- |
| Lost/unavailable attempt, exact abort, different successful Job | Reproduced stuck incident before the fix; now resolves only after complete current promotion |
| Missing or still-unsettled original proof | Incident remains active despite successor success |
| Several failed Jobs replace the displayed observation | Every historical uncertainty is checked; an older unresolved operation prevents resolution |
| Proof disappears between initial inspection and writer transaction | Resolution is refused |
| Source advances or current maintenance authority is unavailable | Startup retains the incident |
| Restart with already-promoted successor and persisted incident | Resolution is idempotent; no maintenance dispatch, original records/history preserved |
| Real conversation completes after apply is sealed, before provider entry | Actual Vector plugin path refuses stale input; no embedding dispatch; exact receipt recovery proves abort; a fresh Job catches up and the incident resolves |
| Real Chrome, disposable Core 18775/Shell 5177 | The exact “Related-item indexing failed. You can continue chatting.” / “Outcome unconfirmed” panel changed to “No unresolved observed failures.” after fixed Core restart, without a page reload |

Focused commands and results:

```sh
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests tests.integration.substrate.operational_failures.test_relevance
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries tests.architecture.repository.test_accepted_operational_failure_adr tests.integration.substrate.operational_failures.test_index_rebuild
.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins --work-dir /tmp/branespace-index-settlement-rd-20260923
.venv/bin/ruff check branespace/app/services/operational_failures/relevance.py tests/integration/substrate/operational_failures/test_relevance_settlement.py tools/development/reliability_rehearsal.py
git diff --check
```

Results: 20 focused tests passed in 37.456s; 41 boundary/recovery tests passed in
36.513s; all eleven integrated phases passed with two ready indexes and fourteen
deterministic embedding calls. Ruff and diff checks passed. Browser preparation
used normal actual-plugin record creation, a deterministic source-advance
interleaving, exact abort, and successful successor; only incident resolution
was withheld to retain the old-version state. Startup added no maintenance
embedding call; the connected Shell made a separate ordinary query embedding.

Content-free evidence is in `/tmp/branespace-index-settlement-live-evidence.json`
and `/tmp/branespace-index-settlement-*.log`. The live read-only proof check
confirmed both current promotion metadata and settlement of all original
outcomes. The original transient exception was not preserved as a specific
diagnostic, so its exact throw site is not claimed; the demonstrated source-
advance interleaving produces the same durable recovery sequence. Live loading
of this correction remains the operator's restart step. No paid model call,
exhaustive suite, release build, qualification, or concurrency redesign was run.

Browser evidence is also retained in
`/tmp/branespace-index-settlement-browser-evidence.json`. The bookmarked tab
reloaded under its existing browser binding and showed `Operational status:
Normal`, with related records still present. The test tab and owned processes
(Core 77364/78058, Vite 77262) were stopped, and the disposable home/catalog was
removed. Ports 18775/5177 were free afterward; the operator's Core 68084 on 8774
and Shell 5563 on 5173 remained running unchanged.

## Record warning on a conversation-only node (2026-09-23)

**Mode: R&D; focused conformance, not release qualification.** The subsequent
report was the composer warning “Related records could not be checked.” It was
distinct from the persisted Operational incident above. Read-only owner
inspection of the live home found zero activated domain record types, zero
active operational failures, and a ready conversation index at revision 12
(Job `9856a002-7040-4857-a42f-8efe246785ca`). The original failed HTTP response
was no longer retained in the browser; the warning had cleared by the time of
inspection. Its exact response code is therefore not claimed.

Two concrete defects were reproduced before changing implementation:

1. The Shell's record projection queried the whole relevance federation even
   when Core's validated record catalog was empty. On a conversation-only node,
   an intermediate conversation-index state could consequently produce an
   unrelated record warning. The empty-catalog regression failed with three
   unwanted requests across refresh/invalidation; an empty catalog is now idle
   and makes no record query. Adding a record plugin starts the lane normally;
   removing it invalidates in-flight responses and clears the record projection.
2. Actual query preparation against an active build produced HTTP 425 for the
   message endpoint but HTTP 503 for federation. The record bridge/controller
   also lacked the indexing-pending outcome. Federation now reports the closed
   `relevance.indexing_pending` code with 425/Retry-After only when every enabled
   lane is explicitly deferred before dispatch and at least one has an active
   build. The Shell preserves loading and rechecks while the same view owns the
   request. Existing warnings remain until a successful result proves recovery.

No algorithm, kernel policy, persistence contract, release binding or grant was
changed. Missing indexes without an active build remain unavailable; this change
does not invent scheduled work. Mixed accepted results remain partial and are
not automatically replayed. Missing authority, genuine failure, lost responses
and uncertain effects retain their existing behavior.

| Sequence | Expected and actual result | Regression / evidence |
| --- | --- | --- |
| Empty catalog → repeated conversation revisions/invalidation | No record query and no record warning | `records/neighborhood.test.ts`; live catalog read; actual plugin disable in rehearsal |
| Empty catalog → record plugin appears → disappears during a read | Start the applicable lane; reject late results after removal | Controller lifecycle regression |
| Active build → current promotion | Pending, no query dispatch/model call while pending, then normal result | Real preparation + both HTTP adapters; actual Vector/Conversations rehearsal |
| Pending + busy / missing grant / unavailable / uncertain lane | Only entirely undispatched deferrals retry; other states stay visible | Backend mixed-lane regression |
| Accepted result + pending lane | Return partial results once, without whole-federation replay | Backend regression |
| Pending → success; known failure → pending → success | No new error during normal progress; retain known problem until verified success | Bridge/controller regressions |
| Lost response / disposed view / removed catalog | No implicit repeat; reject obsolete completion | Controller adversarial regressions |
| Two further turns, bookmarked reload, Core restart while pending | Conversation-only browser makes zero record-federation requests; message reads recover | Chrome 107392908, disposable Core 18775/Shell 5177; 1,088 samples, zero record-warning samples |

Exact verification commands (repository root unless shown):

```sh
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_indexing_attention_http
.venv/bin/python -m unittest tests.unit.app.server.test_relevance_federation_composition tests.integration.relevance.federation.test_http tests.architecture.repository.test_import_and_core_boundaries
npm --prefix shell/web run test:interaction -- src/modules/spatial/records/neighborhood.test.ts src/bridge/relevance/relevanceSemanticRecordClient.test.ts src/modules/spatial/records/domainRecordSpatial.integration.test.ts src/modules/spatial/workspace/module.interaction.test.ts
npm --prefix shell/web run typecheck
.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins
.venv/bin/ruff check branespace/app/server/features/relevance_federation/composition.py branespace/surfaces/http/features/relevance/relevance_federation/contracts.py branespace/surfaces/http/features/relevance/relevance_federation/routes.py tests/integration/relevance/maintenance/test_indexing_attention_http.py tools/development/reliability_rehearsal.py
git diff --check
```

Results: 10 HTTP/preparation tests passed in 14.356s; 63 adapter/HTTP/boundary tests
passed in 28.743s; 49 Shell tests passed; typecheck, Ruff and diff checks passed.
The final disposable integrated run passed all 12 phases, with 15 deterministic
embedding calls and one ready index after normal CRM disable. Its first run
reached the correct complete federation with zero results, but a new fixture
assertion mistakenly expected the message endpoint's `empty` state. That fixture
assertion was corrected to federation's `complete` plus empty results before
the final passing run. No exhaustive suite or release artifact was rebuilt.

Browser control used `/tmp/branespace-record-browser.py`, with actual supported
Conversations/Local Vector plugins, normal Core/browser binding and real HTTP
queries. Canonical test Run facts and a deterministic embedding provider avoid
paid inference; worker scheduling was held to expose catch-up and restart
transitions. Initial and post-restart message queries returned 425 while pending
and 200 after promotion; neither sequence sent a record-federation request.
The restart reused the existing browser binding without reauthorization. Browser
tooling stalled while detaching earlier read-only live diagnostics; this was
not an application failure and is not counted as recovery evidence.

Evidence: `/tmp/branespace-record-warning-evidence.json`,
`/tmp/branespace-record-browser-final.json`, and
`/tmp/branespace-record-{pending-before,shell-before,pending-focused,shell-focused,boundaries,typecheck,integrated-final,browser-core,browser-restarted}.log`.
The test tab was closed; owned Core PIDs 88825/95947 and Vite PID 89101 were
stopped; ports 18775/5177 were released. The disposable home/catalog was removed.
The user's Core 80846/8774 and Shell 5563/5173 remained running unchanged. No live
home, permission, release, model selection or service lifecycle was modified.

Remaining limits: the exact original transient HTTP response is unavailable;
paid inference and production qualification were not run. The browser recovery
case specifically matches the reported conversation-only installation. Record
plugins, pending federation and mixed outcomes have focused bridge/controller,
real HTTP and actual-plugin rehearsal coverage; this is not a claim over every
provider, latency or partial-federation combination.
## Transient indexing incident after restart, 20:32 (2026-09-23)

This follow-up explains the observed recovery; it does **not** establish or fix
the initial trigger. Earlier source-growth and query-admission reproductions
must not be presented as proof of this incident's cause.

Read-only inspection of the live event, coordination and canonical message
stores found the following sequence (Europe/Prague):

| Time | Owner evidence | Consequence |
| --- | --- | --- |
| 20:31:33.453 | Turn accepted, event 1621; message corpus becomes 13 | One new user message needs indexing |
| 20:31:52.349 | Apply operation opens on job `af243d7c-88e9-4260-8829-4f5dc1daf35e`; seed settled through corpus 12 | Exact operation retained before dispatch |
| 20:32:16.087 | Failure observed, event 1653, `indexing_outcome_unknown` | Alternate law is an actual durable incident |
| 20:32:16.627 | Provider recovery proves `not_committed`; job invalidated | Replacement is permitted only after this exact proof |
| 20:32:16.942 | Failure observation updated, event 1658 | Availability incident remains until complete recovery |
| 20:32:22.616 | Reply completed, event 1678; corpus becomes 14 | This happens **after** the failed attempt |
| 20:32:40.856 | First indexing embedding starts, event 1681 | Failed attempt never reached an indexing embedding start |
| 20:33:04.172 | Successor `47f9638d-f7dc-4bde-a427-42eebe88b910` promotes through corpus 14 | Current index is complete |
| 20:33:06.177 | Failure resolved, event 1686 | Normal law follows proved recovery |

Current active failure count was zero. The canonical source feed confirms no
source change between opening and failure. This excludes the previously
reproduced reply-completion race for this particular occurrence. There is no
evidence here that another user authorization was required.

The local Ollama server's existing HTTP access log was read without issuing
requests. The selected 20:31–20:33 window contains 1,026 completed requests,
all HTTP 200: 683 `/api/tags`, 340 `/api/show`, and three `/api/embed` calls.
The first two embeddings belong to Memory, the last to the successful indexing
successor. These logs do not prove all host-side checks succeeded. Safe metadata
only is retained in `/tmp/branespace-transient-index-live-evidence.json` and
`/tmp/branespace-index-ollama-live-http-metadata.json`; no prompts, responses,
vectors, credentials or model identifiers were extracted.

### Diagnostic defect corrected

The maintenance exception handler discarded the cause before scheduling exact
receipt recovery. Bound embedding preflight also collapsed runtime, binding,
handler and authority failures into the same unavailable result. Existing
durable records therefore cannot distinguish the original failed check.

The Core console now emits `indexing_receipt_recovery_required`, correlated by
Job and operation IDs, with bounded trusted-host module identities and line
numbers. Bound embedding failures report a host-authored preflight stage.
Neither logger records exception prose, provider paths, local variables, model
inputs, settings or credentials. A broken diagnostic sink cannot change the
operation result. Outcome classification, permission checks, durable recovery,
and warning presentation are unchanged.

### Bounded checks and remaining gap

| Scenario | Expected | Observed / coverage |
| --- | --- | --- |
| Actual Local Vector + CRM + Conversations with concurrent canonical job events | Complete current generation without spurious uncertainty | Three rebuilds passed alongside 246 Job creation events; disposable deterministic embedding provider |
| Actual Ollama 0.1.14 adapter + Local Vector 0.1.3 with an isolated HTTP server returning deterministic embeddings | Normal lifecycle, exact grants, indexing and rebuild survive concurrent activity | Passed alongside 605 Job creation events; all HTTP requests stayed on the disposable server; 444 tags, 221 show, two embed calls across the entire probe |
| Failure before provider receipt, with private exception text | Preserve exact unresolved operation; emit safe correlated diagnostics | Regression passes; subsequent exact `not_committed` recovery still works |
| Diagnostic sink throws | Original recovery path remains available | Regression passes |
| Bound model preflight fails before dispatch | Identify failing stage; disclose no input or exception; make zero model calls | Binding-resolution regression passes |

The metadata-request counts expose repeated preparation work worth investigating;
they are not proof of the initial failure, nor a per-turn performance benchmark.
The probes do not execute the user's paid agent/Memory workflow or computer
provider. Ordinary concurrent writes alone did not reproduce the failure.
The original exception remains unavailable; the new diagnostics are needed to
identify that check if it recurs. Do not label this recurrence fixed.

Exact probe commands (both exited zero; generated homes removed):

```sh
PYTHONPATH=. .venv/bin/python /tmp/branespace-index-concurrency-probe.py
PYTHONPATH=. .venv/bin/python /tmp/branespace-index-ollama-probe.py
```

The second command required sandbox escalation solely for its ephemeral
loopback listener. Its HTTP server was shut down, closed and joined in `finally`.
No live home, running user Core, permissions, activated release, or paid model
was changed. User Core PID 3672 was only inspected read-only.

Focused diagnostics/settlement command: **9 passed, 24.732s**.

```sh
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement tests.integration.models.embedding.test_bound_model_embedding_invocations.BoundModelEmbeddingInvocationTests.test_preflight_diagnostic_names_boundary_without_disclosing_exception_or_input -v
```

Architecture command: **35 passed, 24.605s**.

```sh
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries
```

Bound embedding/maintenance regression command: **38 run in 542.618s; 36
passed, two failed because existing test doubles omitted the already-present
`before_provider_dispatch` keyword**. Inspection of HEAD confirmed the mismatch
predated this change. Both doubles now accept and assert the expected absent
hook, so their retained authority guards actually execute. Only those two
tests were rerun: **2 passed, 24.452s**. The full modules were not repeated.

```sh
.venv/bin/python -m unittest tests.integration.models.embedding.test_bound_model_embedding_invocations tests.integration.relevance.maintenance.test_service -v
.venv/bin/python -m unittest tests.integration.models.embedding.test_bound_model_embedding_invocations.BoundModelEmbeddingInvocationTests.test_outer_revalidation_is_retained_by_the_typed_provider_membrane tests.integration.models.embedding.test_bound_model_embedding_invocations.BoundModelEmbeddingInvocationTests.test_typed_provider_guard_rechecks_retained_child_grant -v
```

Final diagnostic redaction/recovery checks, after disambiguating host module
names in the log: **2 passed, 11.625s**.

```sh
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_worker_diagnostic_preserves_uncertainty_and_excludes_private_errors tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_diagnostic_sink_failure_cannot_replace_operation_recovery -v
```

Disposable integrated rehearsal: all 12 phases passed, 15 deterministic
embedding calls, one ready index after record-plugin disablement.

```sh
.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins
```

A final actual-Ollama-adapter failure fixture added a canonical CRM record,
settled its seed, then returned one HTTP 503 for model metadata after opening
the apply operation. The diagnostic identified model-options resolution; no
embedding was dispatched for the failed attempt. Exact provider abort proof,
a successor generation and HTTP Operational status returning to Normal all
passed. This tests diagnostic usefulness and recovery; the injected HTTP 503
is **not** established as the live incident's cause (its recorded requests were
200). The server, child transports and temporary home were cleaned up.

```sh
PYTHONPATH=. .venv/bin/python /tmp/branespace-index-metadata-failure-probe.py
```

The initial version of that fixture incorrectly used an explicit rebuild of
an already-current corpus and expected an automatic successor. Reconciliation
correctly found no new indexing demand; its final Normal assertion failed.
That failure is retained in `/tmp/branespace-index-metadata-failure-initial.log`.
The corrected fixture creates new source demand, matching this incident's
seeded/lagging sequence. No production behavior was changed to satisfy it.

Ruff check/format checks and `git diff --check` passed for the changed source
and tests. Changed files remain below 1,000 lines; affected directories remain
at or below 15 entries, excluding generated bytecode. No new architecture
ownership or state-machine semantics were introduced. No release qualification,
release build, full repository suite, new live browser turn, or paid agent run
was performed. The original initial-failure cause is still an open finding.

### User-requested development environment reset (2026-09-23)

R&D operations only. The user explicitly requested retiring existing development
instances and starting from an empty environment, with onboarding left to them.
This replaces the prior prohibition on modifying those homes for this reset;
it does not authorize model calls or establish that historical state caused the
indexing incident.

Before mutation, the development-service dry run found no remaining processes,
and ports 8774, 5173 and 5179 were free. Two persistent homes, one previous
backup and five abandoned test homes were moved into one private inactive
archive. The archive manifest records each exact original path. Existing
Registry Wrangler state and Shell/Registry Vite caches were also retired.
Ollama, installed models, source checkouts, and dependency installations were
preserved. The old Chrome Shell origin's two Branespace IndexedDB databases,
local storage and session storage were cleared; its old session tab was left
blank. No other browser origin was cleared.

The fresh active home is `/Users/ivansivak/.branespace-dev`. Retired state is at
`/Users/ivansivak/Branespace-reset-archives/20260923T193705Z`; this is an archive,
not an initialized replacement instance or a supported storage-rollback repair.

Verification commands and results:

```sh
bash tools/development/stop-dev-services.sh --dry-run
.venv/bin/python -m branespace init --home /Users/ivansivak/.branespace-dev
.venv/bin/python -m branespace doctor --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
.venv/bin/python -m branespace onboarding status --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
# Run in the sibling branespace_web workspace; local development database only:
WRANGLER_SEND_METRICS=false CI=1 npm run registry:db:prepare:local
```

All commands passed. Core applied 67 migrations; Registry applied its three
packaged migrations. Doctor reported healthy, with 30 discovered manifests,
zero conflicts, and no installed, enabled, activated or runtime-loaded plugins.
Onboarding reported `needs_setup`, with no inference or embedding default.
Read-only data-layer store inspection found zero events, Jobs, plugin lifecycle
records, permission grants, scoped grants, connections and active Operational
failures. The fresh home is mode 0700. SHA-256 comparison preserved all 37
pre-existing changed files before this ledger append. The three development
ports remain stopped; no servers or model calls were started for this reset.

Safe reset metadata is recorded in `/tmp/branespace-reset-result.json`.
The older IDE launcher named `run core` still points to the retired testing
home. The initial reset handoff recommended `branespace serve for web dev`
after checking its home path only; a subsequent user-prompted inspection found
that launcher incomplete. It lacks the sibling plugin root, nested computer
provider root, `--shell-url`, and both development Registry environment
variables. Use the complete Core command in
`plugin-workspace-and-local-registry.md`, targeting the fresh development home,
then open its new trusted launch URL for onboarding. The saved IDE launchers
were not edited. Product tests and release qualification were not rerun for
this operational reset. Reproduction after fresh onboarding remains necessary
to assess the original unexplained failure.

### Fresh onboarding: Ollama model-role metadata mismatch (2026-09-23)

During fresh onboarding, the user observed
`MedAIBase/Qwen3-VL-Embedding:2b` in the inference dropdown while other installed
embedding models were absent. Expected: inference candidates advertise
completion support, and embedding candidates advertise embedding support;
discovery must not depend on a hard-coded model-name list.

Read-only `/api/version`, `/api/tags` and `/api/show` inspection of the user's
local Ollama 0.34.2 found:

| Installed model | Reported capabilities |
| --- | --- |
| `MedAIBase/Qwen3-VL-Embedding:2b` | `tools`, `completion` |
| `nomic-embed-text-v2-moe:latest` | `embedding` |
| `qwen3-embedding:0.6b` | `tools`, `thinking`, `embedding` |
| `qwen3-embedding:4b` | `tools`, `embedding` |
| `qwen3-embedding:latest` | `tools`, `embedding` |

The Ollama plugin reads installed tags and exact model details, filters on
`completion` or `embedding`, and rechecks exact model digests. Its catalog has
no model-name allowlist; Ollama's onboarding suggestion tuples are also empty.
The reported capabilities explain the observed dropdown distinction. The
MedAIBase model's own metadata labels its purpose as multimodal embedding,
and its [publisher page](https://ollama.com/MedAIBase/Qwen3-VL-Embedding:2b)
describes that purpose while presenting a chat invocation example. Thus the
metadata disagrees with the advertised purpose. This inspection does not
distinguish a packaging/conversion error from an Ollama classification problem
and does not establish working inference or embedding execution for that model.

The existing focused capability-filter regression passed: **1 test, 0.023s**.

```sh
# Run in the sibling branespace_plugins/provider.ollama checkout:
PYTHONDONTWRITEBYTECODE=1 /Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_provider_options.OllamaProviderOptionsTests.test_catalog_uses_connection_settings_and_filters_capability_honestly -v
```

No plugin, Core, Shell, live settings or lifecycle behavior was changed. No
model inference or embedding was invoked, and no service was restarted.
The current plugin does not admit this exact model as an embedding target
because Ollama does not advertise its required capability. Its intended
multimodal embedding execution remains unverified and unsupported by the
current Ollama plugin's text-only embedding contract. This is separate from
the earlier unexplained indexing failure.

Follow-up confirmed the distinction against the earlier task, `milestone 1 -
phase 19`: its 2026-09-23 implementation connected multimodal metadata, scoped
authority, material dispatch, and Local Vector image indexing/retrieval. Its
completion report explicitly used a synthetic image and local provider fixture,
and retained the requirement for a compatible multimodal embedding provider.
The current Ollama 0.1.14 manifest advertises only `model.embed.v1`; its request
builder serializes `text_inputs` to `/embed`, and it registers no multimodal
embedding handler. Thus today's Core/relevance work exists, but the concrete
Ollama multimodal provider implementation remains a Branespace integration gap.
Correcting the upstream model capability metadata alone would not complete that
path. This follow-up was source/history inspection only, without live changes.

### Ollama multimodal adapter feasibility (2026-09-23)

Before implementing the missing adapter, inspected Ollama's official embedding
API documentation and the upstream source for the locally observed version,
0.34.2. The prerequisite is absent: `/api/embed` accepts a string or array of
strings, rejects object/array-of-object input with HTTP 400, and calls its
runner's embedding operation with text only. `api.EmbedRequest` has no image
field. The older `/api/embeddings` route also passes a textual prompt only.
Vision-capable chat is a separate API and does not supply the required aligned
image/text embedding output.

Primary evidence:

- [Documented embedding inputs](https://docs.ollama.com/api/embed)
- [Ollama 0.34.2 request schemas](https://github.com/ollama/ollama/blob/v0.34.2/api/types.go#L554-L573)
- [Ollama 0.34.2 embedding handler](https://github.com/ollama/ollama/blob/v0.34.2/server/routes.go#L752-L960)

Consequently, fixing model capability metadata and adding a Branespace handler
cannot by themselves provide image embeddings through this Ollama version.
The implementation needs a serving backend with actual image-embedding support,
either an Ollama implementation of that facility or a separately owned provider
for another backend. No unsupported image request format, name override,
caption-based substitute or provider capability claim was added. The current
text-only adapter behavior remains appropriate for this API.

This was a contract/source feasibility check, not an executed image-embedding
compatibility test. No test server, model, download, inference, lifecycle change,
new dependency or live configuration change was started. `git diff --check`
passed for this ledger update; product suites and release qualification were
not run because no executable behavior changed.

### Onboarding permissions and the first conversation (2026-09-24)

R&D scope: finish onboarding with explicit, inspectable profile, relevance,
embedding-model and source-indexing permissions, then run a conversation in
the same Core lifetime. The user explicitly deferred Ollama structured-output
support. This is bounded onboarding evidence, not release qualification or a
claim that every provider/profile combination works.

The baseline exposed three separate causes that could look like a permissions
problem to the user:

1. Saving defaults closed onboarding without offering the required grants.
   Granting them later could not repair a runner still using the empty
   pre-onboarding runtime snapshot. The real-plugin regression failed with
   `agent provider is not active for agent.run` and, independently,
   `mounted computer resources unavailable`.
2. Once the runner used the published catalog, the real browser's first prompt
   failed preparation with `Web presenter session is unavailable`. The
   empty-catalog expansion minted a second host generation ID, while the
   presenter registry and session worker retained the first. A regression with
   a real presenter issued before HTTP onboarding reproduced this exact error.
3. Settings → Profiles retained its empty startup catalog until manual refresh,
   making the suggested recovery path misleading.

The runner now captures the current mounted runtime once per authority check
and resolves computer selections from the current catalog. The existing
operation-scope registry owns one host lifetime ID across the permitted
ADR-146 empty-catalog expansion. A new registry still mints a different ID;
an old presenter cannot cross that boundary. Resource identities, exact grants,
revocation, execution approval and stop fences remain enforced. Settings and an
initially unavailable workspace refresh their read projections when onboarding
publishes the configuration change.

| Scenario | Expected behavior | Actual result / regression evidence |
| --- | --- | --- |
| Blank startup → HTTP onboarding → missing, granted, revoked history authority | New catalog visible; missing/revoked grants still fail closed | Real staged-plugin test failed before the runner fix and now passes all three authority states. |
| Pre-onboarding worker → new computer selection | Resolve the published catalog without retaining the stopped empty catalog | Real staged-plugin regression passes. |
| Presenter issued before onboarding → same host expansion → different host lifetime | Original presenter survives the expansion, but cannot bind to another lifetime | New regression reproduced the browser failure before the host-ID fix; now passes both acceptance and rejection checks. |
| Save defaults → Permissions step | No implicit grants; wizard stays open and exposes each exact scope | Browser showed the new fifth step with missing permissions; interaction coverage asserts no grants from save alone. |
| Explicit profile, relevance, embedding and indexing grants → Finish | Read current grants again before closing | Browser showed active grants and enabled Finish; regression injects revocation on the final read and prevents completion. |
| Profile binding changes during consent | Require review of the new exact binding; do not apply the old review | Interaction regression passes. |
| Grant response lost, late response after disposal | Preserve uncertainty; reconcile through a read without repeating the command; ignore obsolete responses | Focused interaction regressions pass. |
| Close/defer or reload → reopen Setup | Resume permission review without reapplying defaults | Browser used Review setup permissions after reload; regression asserts no new apply operation. |
| Empty Settings profile catalog → onboarding configuration change | Newly created profiles visible without manual refresh | Strengthened SystemSurface regression passes. |
| Earlier failed context attempt → grant permission | Preserve the failed attempt as history; never automatically rerun it | Message now explains that the earlier attempt stopped and a new submission is needed; rendering regression passes. |

The relevance disclosure also now describes the actual exact source/purpose/
destination scope and its revocation or binding-change lifetime. It no longer
incorrectly claims that the grant only applies to the currently displayed
conversation.

Compatibility gap deliberately left open: current Memory 0.2.4 requires
`model.infer.structured.v1`; Ollama 0.1.14 does not register that capability.
The default Memory-enabled profile therefore reports an unavailable Memory
binding before authorization. The wizard displays that owner-defined reason
and directs the user to Settings → Profiles; it neither grants anyway nor
silently disables Memory. The user chose to defer the provider feature. For
the browser rehearsal only, Memory was explicitly turned off in the disposable
profile through its normal editor.

Focused verification (repository root unless otherwise stated):

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest \
  tests.integration.onboarding.test_conversation_runtime_expansion \
  tests.unit.app.services.agent_sessions.test_sequential_presenter_binding \
  tests.unit.app.runtime.test_plugin_runtime_stop_evidence -v
# 31 passed, 43.106s

PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest \
  tests.integration.agents.runs.invocation.test_external_conversation_history \
  tests.integration.agents.runs.invocation.test_native_tool_model_authority \
  tests.architecture.plugins.test_runtime_activation_boundaries \
  tests.architecture.computer.test_mounted_and_direct_execution_architecture -v
# 41 passed, 86.153s after the runner fix

PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest \
  tests.architecture.plugins.test_runtime_activation_boundaries \
  tests.architecture.computer.test_mounted_and_direct_execution_architecture -v
# 34 passed, 3.963s after the host-lifetime fix

# In shell/web:
npm run typecheck
# Passed
npm run test:interaction -- src/host/onboarding \
  src/host/permissions/SystemRelevancePermissionsPanel.interaction.test.tsx \
  src/modules/agentic/sessions/computerApproval.interaction.test.ts \
  src/host/app/SurfaceHost.interaction.test.ts \
  src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx
# 9 files, 150 tests passed, 5.29s
npm run test:interaction -- \
  src/host/system/composition/SystemSurface.interaction.test.tsx \
  src/host/system/profiles/functionTools/FunctionToolProfilesPanel.interaction.test.tsx
# 2 files, 39 tests passed, 5.07s
```

The SystemSurface run also exposed one stale test using the retired Expand
Agent Run contracts control. Its assertion now uses the existing View Agent
Run contracts dialog and portal, matching the current dedicated panel tests;
no contract-view product behavior was changed.

Disposable integrated rehearsal commands:

```sh
BRANESPACE_DEVELOPMENT_MODE=1 PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python -m tools.development.onboarding_rehearsal \
  --port 8877 --shell-url http://127.0.0.1:5273/
# In shell/web, separately:
BRANESPACE_API_TARGET=http://127.0.0.1:8877 npm run dev -- --port 5273
```

The harness stages actual Core, Agentic Engine 0.3.24, Ollama 0.1.14, Memory
0.2.4, Local Vector 0.1.3 and macOS computer 0.3.1 plugins from explicit local
roots, then uses normal onboarding installation/configuration/activation and
the browser handoff. Only the model HTTP responses are deterministic loopback
fixtures. An early harness omitted `core.artifacts`; that fixture defect was
corrected before drawing product conclusions. All Core manifests are now
staged. No paid model or live-home operation is part of the harness.

Final browser result: explicit profile, relevance-query, embedding-model and
source-indexing grants were shown as active. Finish performed its fresh read
and closed the wizard. `Hello` completed in 4s; reloading the bookmarked session
URL restored that durable exchange and active authority, then `Hello again`
completed in 8s. Both responses were `Hello from the disposable model fixture.`
The final System menu reported **Operational status: Normal**. The fixture
recorded exactly two `/api/generate` and two `/api/embed` requests; no real model
was invoked. The long interactive rehearsal also made 923 `/api/show` metadata
requests; this is not an inference count or a performance benchmark.

Core and Vite were stopped, the temporary browser tab closed, and the harness
removed its temporary home. `lsof` found no listeners on 8877, 5273 or the
fixture's 53317 port; a process-name/home-prefix check found no remaining
rehearsal processes. The live home and live services were not changed.

Final source checks:

```sh
.venv/bin/ruff check \
  branespace/app/services/agents/sessions/runtime/sequential_runtime.py \
  branespace/app/services/extensions/runtime/computer/computer_mount_state.py \
  branespace/app/services/extensions/runtime/mounted/scopes.py \
  tests/integration/onboarding/test_conversation_runtime_expansion.py \
  tools/development/onboarding_rehearsal.py
# All checks passed
git diff --check
# Passed
```

Remaining limits: this rehearsal does not establish current Memory/Ollama
compatibility, real-model quality, multimodal embedding support, same-home Core
restart recovery, or multi-tab race coverage. Existing ledger scenarios retain
their own evidence and limits; they are not implicitly rerun here. The broad
product suites, release qualification, repinning and release artifact builds
were not run. Vite logged a Solid computation-disposal warning during the
development session; its cause was not established in this slice and it is not
counted as resolved by the passing onboarding workflow.

## Ollama structured retention follow-up — 2026-09-24

**Mode: R&D.** The user subsequently authorized the previously deferred Ollama
structured-output implementation. This slice implements the existing Accepted
ADR-071 / ADR-081 provider contract and ADR-121 structured-retention amendment;
it introduces no new contract, Memory strategy, authority, or persistence owner.
The earlier deferral above remains historical evidence, not the current support
decision. No live home, live release, running user service, or paid model was used.

### Baseline and implementation

The current provider rejected a valid `model.infer.structured.v1` retention
request and did not declare that exact contract. The first focused handler test
failed before implementation with `CapabilityProviderFailure`. Ollama's official
[structured-output documentation](https://docs.ollama.com/capabilities/structured-outputs)
and [`/api/generate` contract](https://docs.ollama.com/api/generate) specify a JSON
schema object in `format`; an ordinary text response containing JSON is not a
substitute for requesting that contract.

The sibling `branespace_plugins/provider.ollama` candidate is now version
**0.1.15**. It declares the exact structured sidecar on the existing inference
provider, sends the schema intact through `format`, preserves input order and
configured generation options, and uses a complete non-streaming response.
Only terminal `stop` plus strict JSON/result-schema validation produces a value.
Token-limit and other terminal stops expose no partial value. Invalid requests
fail before model dispatch; ambiguous, malformed, or schema-invalid responses
fail closed. Transport failures are sanitized and never automatically retried.
Cloud model rejection and current local-model checks remain in force.

The existing request/response codecs were moved into `ollama_protocol.py` to
keep the runtime below 1,000 lines. AST comparison verified that all pre-existing
algorithm definitions except the handler dispatcher and registration were
unchanged. Two manifest/entrypoint tests moved into `test_registration.py` to
keep the existing inference test file below the same limit. Pre-existing dirty
tool and token-accounting work was preserved; no compatibility lock, verifier
inventory, artifact, or registry publication was rebuilt.

### Bounded coverage and actual results

| Scenario | Expected behavior | Actual result / evidence | Remaining limit |
| --- | --- | --- | --- |
| Exact structured request → official native schema → complete value | Preserve schema and text order; independently validate the result | Pass: 13 new provider tests, including all admitted schema shapes, enum/const, optional properties, byte limits and integer restrictions | Fixtures do not establish every native backend's schema support |
| Invalid request; unavailable/remote model; malformed/ambiguous/truncated response | Reject safely; no ordinary fallback, partial activity, or automatic retry | Pass: pre-dispatch rejection and one-attempt failure regressions; token-limit results carry no value | No real network interruption or live model-quality test |
| Structured request → ordinary request through the real HTTP child process | No schema or request state leaks between calls | Pass: disposable loopback server, actual subprocess transport, exact wire assertions | No cloud or multimodal embedding support added |
| Fresh actual-plugin onboarding → exact profile/semantic grants → Memory-enabled conversation | Memory may observe through the selected provider and preserve a valid proposition | Pass for Memory: four completed turns, one retained proposition and three declined observations; eight durable Memory outcomes all `success` | Separate indexing finding below prevents claiming a wholly clean reliability rehearsal |
| Saved memories → bookmarked-session reload → later turns | Retained memory survives reload and is recalled into the agent input | Pass: Saved memories showed the fixture proposition at revision 1; subsequent recall counts were 1, 1, 1; fixture observed the marker in three agent prompts | Same-home Core restart and multi-tab races were not exercised here |
| Memory work overlaps background indexing | No unresolved uncertainty after settlement; preserve failure evidence | Final Operational status **Normal**, but the first turn briefly showed an operational issue and logged `start_event_unavailable` | Root cause of that particular failure remains unconfirmed; it is not fixed by this provider change |

The disposable harness `tools/development/onboarding_rehearsal.py` now emits
one valid structured retention value, then valid decline values, and records
whether the retained marker reaches subsequent ordinary agent requests. Only
model HTTP responses are fixtures; Core, Ollama 0.1.15, Memory 0.2.4, Agentic
Engine, Local Vector relevance and macOS computer plugins follow normal local
discovery, installation, activation, configuration and authorization.

Four browser turns completed in 33s, 17s, 18s and 32s. These timings include
development diagnostics and are not a model performance benchmark. Final
fixture counts were `/api/generate=8`, `structured_retention=4`,
`/api/embed=9`, `agent_received_recalled_memory=3`, and `/api/show=2058`.
No installed Ollama model was called. The high metadata count also remains a
performance concern; schema support does not resolve it.

### Verification commands and results

From the applied sibling Ollama checkout:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace PYTHONDONTWRITEBYTECODE=1 \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_structured_outputs tests.test_registration \
  tests.test_inference_runtime tests.test_inference_translation \
  tests.test_embedding_runtime tests.test_function_tools tests.test_token_usage -q
# 68 tests passed, 3.271s

/Users/ivansivak/dev/projects/branespace/.venv/bin/ruff check --no-cache \
  ollama_provider.py ollama_protocol.py ollama_structured_outputs.py \
  tests/test_structured_outputs.py tests/test_registration.py \
  tests/test_inference_runtime.py tests/test_embedding_runtime.py tests/test_function_tools.py
/Users/ivansivak/dev/projects/branespace/.venv/bin/ruff format --check --no-cache \
  ollama_provider.py ollama_protocol.py ollama_structured_outputs.py \
  tests/test_structured_outputs.py tests/test_registration.py \
  tests/test_inference_runtime.py tests/test_embedding_runtime.py tests/test_function_tools.py
# Ruff passed; 8 files already formatted (reviewed candidate, byte-identical when applied)
```

From Core:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest \
  tests.integration.memory.observation.test_structured_retention_context \
  tests.architecture.models.inference.test_bound_model_inference_architecture -v
# 12 tests passed, 61.707s

BRANESPACE_DEVELOPMENT_MODE=1 PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python -m tools.development.onboarding_rehearsal \
  --port 8877 --shell-url http://127.0.0.1:5273/
# In shell/web:
BRANESPACE_API_TARGET=http://127.0.0.1:8877 npm run dev -- --port 5273

.venv/bin/ruff check tools/development/onboarding_rehearsal.py
.venv/bin/ruff format --check tools/development/onboarding_rehearsal.py
git diff --check
# Passed
```

The first expanded provider run found a stale version assertion in the embedding
manifest test; that assertion was updated, then the full 68-test focused command
passed against the applied checkout. An earlier sandboxed loopback test could
not bind a port; its authorized disposable run passed. These were not release
qualification runs. Exhaustive Core/Shell suites, frozen verifier inventory,
repinning, release artifacts and canonical evidence were not run.

### Preserved indexing finding and cleanup

Initial diagnostic evidence was:

```text
bound_embedding_preflight_unavailable stage=start_event_unavailable
indexing_receipt_recovery_required job=a01cd756-7f3a-48fc-9c4d-a393828e68c1 operation=b08d61a2-0510-4d7a-bfca-8d512be22b78
```

The handler had not reached embedding dispatch at that failure point. Existing
receipt recovery later settled the indexing state; no manual retry, warning
suppression, grant weakening or home reset was used. Later maintenance attempts
also encountered exact source revision changes before worker dispatch, at
`worker_protocol.py:411`; those are distinct from the initial start-event
failure and must not be conflated with malformed model output.

Temporary content-free stack/timing instrumentation was attached only to the
disposable Core. Subsequent turns did not reproduce the exact start-event
exception. Measured Core writer transaction bodies included 1.266s for Memory
Move admission and 2.023s for callback-delivery currentness validation. This
supports investigating contention, but does **not** prove the initial exception
was SQLite busy or establish its complete cause. No production Core change was
made on that inference. Safe diagnostic files, the exact provider patch, and
eight Memory outcome summaries remain in
`/private/tmp/branespace-ollama-structured-atg8oz5u/`.

The agent-created browser tab was closed. Core PID 85851 and Vite PID 86135 were
stopped, their sessions exited, the fixture server shut down, and the harness
removed its temporary home. `lsof` found no listeners on ports 8877, 5273 or
54149. The new source candidate still requires normal release activation and
current exact permissions in a user's environment; a Core restart alone does
not authorize or replace an already activated fingerprint.

### Second user-requested development reset — 2026-09-24

R&D operations only. The user explicitly requested another empty development
instance and will perform onboarding. Core and Shell were already stopped;
the identified local Registry launcher and workers were stopped before mutation.
The old `.branespace-dev`, local Registry Wrangler state and Shell Vite cache
were moved into the private inactive archive
`/Users/ivansivak/Branespace-reset-archives/20260923T232250.665844Z`.
Its manifest records the three exact retired paths. Earlier archives, source
changes, dependencies and installed Ollama models were retained.

Verification commands:

```sh
bash tools/development/stop-dev-services.sh --ports 8774,5173,5179
# Guarded archive move followed by the standard CLI init:
.venv/bin/python -B /private/tmp/branespace-reset-20260924.py
.venv/bin/python -B -m branespace doctor --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
.venv/bin/python -B -m branespace onboarding status --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
# In the sibling branespace_web workspace, local development database only:
WRANGLER_SEND_METRICS=false CI=1 npm run registry:db:prepare:local
# Back in Core:
bash tools/development/stop-dev-services.sh --dry-run --ports 8774,5173,5179
git diff --check -- docs/development/reliability-scenario-ledger.md
```

All lifecycle and verification commands passed. The fresh home is mode 0700,
with 67 migrations; doctor reports healthy, 30 valid source manifests, zero
installed/enabled/activated/runtime-loaded plugins and zero active grants.
Onboarding reports `needs_setup`, no inference or embedding defaults, and no
default provider connections. Registry applied all three packaged migrations.
The final process check found no development services or occupied target ports.

Browser storage was **not** cleared: browser policy blocked access to Chrome's
site-data settings. No workaround was attempted. Start the services and open
Core's new trusted launch URL in a fresh tab to pair with the new instance.
This reset is not evidence that the transient indexing failure is fixed.
Its earlier diagnostic evidence remains available. No model calls, product
test suites, release builds or release qualification were performed.
Safe reset metadata is in `/private/tmp/branespace-reset-20260924-result.json`.

## Fresh-home recurrence: message growth and GPT-6 Memory — 2026-09-24

R&D only. The user's new home reproduced failures after successful onboarding;
old development state cannot explain this incident. Read-only inspection used
the SQLite data-layer stores and emitted only selected diagnostic metadata.
No live service, home, grant or activated release was changed. The pasted Shell
handoff credentials were neither used nor copied into evidence.

### Confirmed causes and bounded fixes

The reported operation `dceb8d65-a81b-411a-8ee9-21f4682b977f` on job
`7696e699-bfea-412a-bdcd-1b2d1557a51a` was sealed at message-corpus revision 1.
An appended assistant message advanced that corpus before the worker's first
exact-revision guard. The guard raised before invoking the worker. Receipt
recovery subsequently proved `not_committed`; a successor completed indexing.
Failure `447438be-3d95-4b15-a553-acff07e88632` was observed at event 106 and
resolved at 116. This explains the issue that disappeared by itself; the
warning was not proof of an outstanding permission.

The message-source data-layer adapter now provides a bounded, contiguous
append-only proof. The worker may retain its exact sealed operation when only
new immutable messages were added. It does not add the new messages to that
operation; ordinary settlement coalesces the later watermark. Archive, restore,
delete, change-back, a missing feed row, a missing watermark, more than 256
changes, and other source owners supply no such proof. Runtime, release,
binding and permission checks remain in place. No unknown effect is retried and
no operational warning is suppressed.

The remaining active incident `494a229d-0fc6-49b4-af75-cdb32588da09` is separate:
Memory selected `gpt-6-sol`, but OpenAI's structured adapter accepted only its
older finite model set. Ordinary agent inference succeeded; the subsequent
`model.infer.request.structured.v1` call was rejected locally. An offline
regression reproduced that rejection before transport for Sol, Astra and Luna.
The sibling OpenAI source candidate is now 0.1.31, with those exact structured
model claims and tests preserving schema, token budget and response-model
validation. Official model documentation declares structured-output support:
[Sol](https://developers.openai.com/api/docs/models/gpt-6-sol),
[Astra](https://developers.openai.com/api/docs/models/gpt-6-astra),
[Luna](https://developers.openai.com/api/docs/models/gpt-6-luna).
Function-tool and native-tool claims were not widened.

### Focused verification

```sh
.venv/bin/python -B -m unittest tests.integration.relevance.maintenance.test_message_growth -v
# 3 passed, 34.482s; the positive case failed at worker_protocol.py:411 before the fix.
.venv/bin/python -B -m unittest tests.integration.relevance.context.test_message_source -v
# 6 passed, 11.989s.
.venv/bin/python -B -m unittest \
  tests.integration.relevance.maintenance.test_generation_currentness.HostProjectionRecoveryCurrentnessTests.test_source_growth_after_dispatch_keeps_the_validated_receipt \
  tests.integration.relevance.maintenance.test_generation_currentness.HostProjectionRecoveryCurrentnessTests.test_revoked_maintenance_grant_stops_before_next_database_effect \
  tests.integration.relevance.maintenance.test_generation_currentness.HostProjectionRecoveryCurrentnessTests.test_concurrent_unknown_recovery_freezes_blocked_dispatch_without_redispatch \
  tests.integration.relevance.maintenance.test_generation_currentness.HostProjectionRecoveryCurrentnessTests.test_route_and_worker_drift_after_preparation_freezes_without_private_mutation -v
# 4 passed, 46.167s.
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces \
  tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli -v
# 3 passed, 6.351s.

PYTHONPATH=/Users/ivansivak/dev/projects/branespace:/private/tmp/branespace-openai-gpt6-6ljhb046/provider.openai/tests \
  .venv/bin/python -B -m unittest test_structured_outputs test_manifest_and_registration -q
# 15 passed, 0.565s; actual loopback child transport included.
```

The candidate's five changed files were applied to the sibling checkout only
after their original hashes were checked. Applied bytes match tested bytes;
pre-existing provider work was retained. Focused Ruff and formatting checks
passed for all five changed Core Python files and three provider Python files.
The first sandboxed provider run could not bind its loopback port; the authorized
isolated rerun passed. No exhaustive suite, compatibility repin, release build,
canonical qualification or paid model call was run.

### Recovery limit

The existing `request_rejected` incident is invocation-specific and has no
admitted recovery action. A new successful invocation or release activation does
not prove resolution of that recorded episode under the current implementation.
It must not be deleted, hidden, or resolved using unrelated success. Extending
owner-defined recovery for this known failed invocation remains a separate gap;
ADR-167 does not authorize a generic dismissal. The source changes also require
normal exact-release activation and current permissions before use in the live
home. A Core restart alone does not activate a changed plugin fingerprint.

### Disposable real-plugin rehearsal and remaining indexing evidence

The mixed-provider harness used normal discovery, install, activation,
configuration and explicit GUI authorization of OpenAI 0.1.31, Ollama 0.1.15,
Memory, Agentic Engine, Local Vector and local computer plugins. Only model
HTTP responses were synthetic. OpenAI's staged child transport redirected the
fixed vendor URL to the loopback fixture before installation; the actual
adapter, subprocess transport, schema conversion and response validation ran.
A synthetic in-memory vault supplied a fixture-only credential. This establishes
local protocol/lifecycle compatibility, not paid API or model-quality evidence.

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace PYTHONDONTWRITEBYTECODE=1 \
  BRANESPACE_DEVELOPMENT_MODE=1 .venv/bin/python -B \
  /private/tmp/branespace-openai-gpt6-6ljhb046/rehearse.py
# In shell/web, Core 8877 and Shell 5273:
BRANESPACE_API_TARGET=http://127.0.0.1:8877 npm run dev -- --host 127.0.0.1 --port 5273 --strictPort
# Restart the exact disposable fixture with safe diagnostics:
PYTHONPATH=/Users/ivansivak/dev/projects/branespace PYTHONDONTWRITEBYTECODE=1 \
  BRANESPACE_DEVELOPMENT_MODE=1 .venv/bin/python -B \
  /private/tmp/branespace-openai-gpt6-6ljhb046/rehearse_resume.py
# One further fresh-start rehearsal, diagnostic probes enabled from startup:
PYTHONPATH=/Users/ivansivak/dev/projects/branespace PYTHONDONTWRITEBYTECODE=1 \
  BRANESPACE_DEVELOPMENT_MODE=1 .venv/bin/python -B \
  /private/tmp/branespace-openai-gpt6-6ljhb046/rehearse_fresh_instrumented.py
```

The first fixture catalog lacked OpenAI's required `object: list` field. It was
corrected before conversation testing; the rejected catalog was not treated as
a product failure. The first mixed-provider workflow then completed five turns:
two after fresh onboarding and three after a same-home Core restart. A second
tab loaded the same bookmarked session during the fifth turn. All ten model
calls completed, Memory observed five turns, and four later agent requests
contained the retained synthetic proposition. The new append-only proof ran
three times in the real worker. Final active failure count was zero.

However, the first two turns emitted two indexing failures at
`start_event_unavailable`, including job `2d0dcd4e-67d2-48d8-a555-c16cebff5baf`,
operation `25476892-88e9-4522-9847-086a2bead524`. These are distinct from the
user's demonstrated pre-worker message-growth guard. Receipt recovery resolved
them, but that does not establish their root cause. Content-free exception and
transaction probes were added only to the disposable process. The failure did
not recur during the subsequent three turns or the final fresh two-turn run.
Observed writer bodies were around 0.2–1.7s in the resumed run; those timings do
not prove the original failure was database contention. The high repeated
Ollama `/api/show` count remains a performance concern.

The final fresh run had four completed model calls, one retained Memory
proposition, one subsequent recalled item, four successful Memory outcomes,
six embedding calls, three successful append-only proofs, **zero operational
failure observations**, and zero active failures. The real Web Shell's
Operational status dialog displayed **No unresolved observed failures**.
There were 1,082 metadata `/api/show` calls by shutdown. No new model-failure
recovery action or warning suppression was introduced.

Because the original event-publication exception was discarded, Core now logs
bounded Core module/line locations for that exact preflight boundary. It never
logs exception prose, locals, model input, provider paths or credentials. This
is diagnostic improvement, **not a claim that the intermittent publication
failure is fixed**. Focused checks also confirm that a real held SQLite writer
prevents the started event and does not mark or invoke the embedding provider:

```sh
.venv/bin/python -B -m unittest \
  tests.integration.models.embedding.test_embedding_dispatch_checkpoint.EmbeddingDispatchCheckpointTests.test_start_event_failure_retains_host_site_without_private_error_or_dispatch \
  tests.integration.models.embedding.test_embedding_dispatch_checkpoint.EmbeddingDispatchCheckpointTests.test_core_writer_contention_does_not_mark_or_dispatch_embedding -v
# 2 passed, 23.272s.
```

Ruff and formatting checks passed on the final seven changed Core Python files;
`git diff --check` passed in Core and the sibling provider checkout. The added
logging was verified with the focused tests; the last browser process had
already loaded the earlier module, so its positive workflow does not exercise
that final log-only change. Exhaustive suites and release qualification remain
unrun.

Evidence is under `/private/tmp/branespace-openai-gpt6-6ljhb046/`, including
`mixed-first-pass.json`, `mixed-resumed.json`, `mixed-fresh-instrumented.json`,
`final-memory-outcomes.json`, safe timing records and the bounded harnesses.
Read-only live incident metadata is
`/private/tmp/branespace-fresh-onboarding-failure-20260924.json`.
All agent-created Core/Vite/fixture processes exited, both browser tabs closed,
and the disposable homes and saved home copy were removed. Read-only staged
artifact directories needed owner-write mode restored for their removal.
`lsof -nP -iTCP:8877 -iTCP:5273 -iTCP:57568 -iTCP:59856 -iTCP:55120 -sTCP:LISTEN`
returned no listeners. User servers on 8774, 5173 and 5179 were not stopped or
reconfigured. The unresolved publication cause and the existing model-failure
recovery gap prevent claiming complete reliability or release readiness.

## 2026-09-24 — portable structured Memory inference

R&D mode. This owner-requested slice replaces the finite structured-model gate;
it does not claim completion of the wider indexing reliability investigation.
The earlier 0.1.31 model-list extension above is historical evidence, superseded
by this implementation.

### Cause, ownership and change

`STRUCTURED_RESPONSE_MODELS` lived in the OpenAI provider adapter, not Memory.
The 2026-09-15 native-schema-only rule in ADR-071/081 caused the adapter to encode
a finite set of model names and reject unlisted names before transport. Memory
was already provider-agnostic, but its structured child inherited that needless
compatibility restriction. Expanding the list was not a sustainable remedy.

The coordinated, owner-requested ADR-071/081/121 amendment now requires complete
validated structured results without requiring native constrained generation.
Both concrete adapters send the exact schema in an ordinary generation
instruction: OpenAI Responses `instructions`, Ollama Generate `system`. The
selected model, ordered consumer inputs, token budget, exact structured package,
grants and bindings remain unchanged. Native schema APIs are optional; these
implementations need neither native schema support nor a model-name allowlist.
Official protocol references:
[OpenAI text generation](https://developers.openai.com/api/docs/guides/text),
[Ollama Generate](https://docs.ollama.com/api/generate).

Adapters accept raw JSON or one bounded whole-output Markdown fence, with
unlabelled or case-insensitive `json` framing and LF/CRLF. They do not search
prose, choose between JSON candidates, repair malformed JSON, substitute models
or issue another inference. Existing canonicalization and full request-schema
validation still reject duplicates, invalid values and exceeded limits. A
parseable truncated response is not complete. OpenAI's response-model alias is
metadata, not routing authority or independent proof of a remote model identity.
The authorized model is sent unchanged. Ollama's local/remote and response-model
checks remain intact.

Memory source, Core runtime and the immutable structured contract package were
not changed by this slice. Provider wire translation owns framing; Core still
rejects a fenced string masquerading as a canonical structured envelope. Other
tool/embedding model-support policies were not changed. This is not a claim that
every model or API endpoint supports every inference feature.

### Bounded scenario matrix

| Scenario | Expected and actual result | Evidence / regression |
| --- | --- | --- |
| Previously unlisted OpenAI model, exact schema, one request | Baseline rejected locally; candidate sends the exact model and schema once and accepts a validated result | `baseline.json`; provider structured tests; GUI rehearsal using synthetic `gpt-portable-fixture-2099` |
| Ollama generation without native schema API | Baseline sent `format`; candidate sends schema in `system`, preserves prompt/options, needs no `format` | Baseline failing test; real adapter/child transport tests; third GUI turn |
| Schema features outside the old native subset | Full admitted consumer grammar remains enforced locally without dropping constraints | Optional properties, admitted enum size and root-value provider cases |
| Raw / fenced / CRLF / embedded backticks | Whole-output framing accepted; backticks inside JSON strings preserved; exact value budget unchanged | Both provider framing and byte-limit tests |
| Prose, multiple values, duplicates, malformed/deep/oversized JSON, invalid Unicode/numbers | Rejected without repair or another effect | Both provider adversarial cases and host invalid-result cases |
| Refusal, partial generation, token limit, uncertain result | No retained value or automatic retry | Provider completion cases; bound structured integration coverage |
| Missing/revoked exact grant, missing structured declaration, bad schema | Rejected at the existing authority/contract boundary | Bound structured integration and contract tests |
| Onboard → authorize → observe → Core restart → bookmarked reload → recall | All four Memory outcomes succeeded; retained item recalled after restart | `mixed-lifetime-0.json`, `restart-evidence.json`, browser state |
| Change only Memory retention provider through Modules → reload → authorize exact changed profile → converse | UI identified missing Memory retention grant; subsequent recall and Ollama observation succeeded | `mixed-lifetime-1.json`; six successful Memory outcomes in three turns |
| Concurrent indexing and restart | Separate indexing failure episodes recurred, later resolved; this slice does not fix them | Safe diagnostics and durable event evidence below |

### Focused verification commands and results

Provider commands ran in disposable candidate directories under
`/private/tmp/branespace-portable-structured-xefvz0zm/`. The final five changed
files per provider were copied to the sibling checkouts only after checking
all original hashes; every applied byte matches the tested candidate. The
first sandboxed attempts could not bind a loopback server; the explicitly
isolated reruns below passed. This was an environment restriction, not a
successful product test.

```sh
# cwd: candidate/provider.openai
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace:tests \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  test_structured_outputs test_manifest_and_registration -q
# 18 passed, 0.567s; actual loopback subprocess transport included.
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace:tests \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  test_structured_outputs.StructuredOutputsTests.test_framing_cannot_expand_value_budget_and_backticks_inside_json_are_data -q
# One subsequently added adversarial case passed, 0.012s.

# cwd: candidate/provider.ollama
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.test_structured_outputs tests.test_registration -q
# 18 passed, 0.974s; actual loopback subprocess transport included.
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  tests.test_structured_outputs.StructuredOutputsTests.test_framing_cannot_expand_value_budget_and_backticks_inside_json_are_data -q
# One subsequently added adversarial case passed, 0.000s.

# cwd: branespace
.venv/bin/python -B -m unittest \
  tests.integration.models.inference.test_bound_structured_inference \
  tests.contract.models.inference.test_model_inference_structured_contract \
  tests.architecture.repository.test_accepted_runtime_contract_adrs.ProjectMetadataTests.test_accepted_memory_adr_closes_identity_and_amendment_gate -q
# 22 passed, 106.064s.
.venv/bin/python -B -m unittest \
  tests.architecture.models.inference.test_bound_model_inference_architecture \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound -q
# 12 passed, final documentation check 0.055s.

# cwd: branespace_plugins/memory (unchanged)
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace:tests \
  /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest \
  test_local_vector_memory_structured_retention -q
# 8 passed, 0.015s. Total: 80 distinct focused test cases passed.
```

Ruff `check --no-cache` and `format --check --no-cache` passed on these nine
Python files: the two changed Core test modules, the onboarding rehearsal
fixture, and each provider's structured adapter, structured tests and
registration tests. Final `git diff --check` passed in Core and both providers.
The challenge pass checked consumer/adapter ownership, unchanged authority,
schema preservation, bounded framing, completion evidence, alias handling,
single-effect behavior and activation prerequisites. No further defect in this
slice was demonstrated.

Structure review found no new oversized source file or new production module.
The existing OpenAI `openai_provider.py` is 1,371 physical lines and remains an
unmodified violation of the invoked skill's 1,000-line limit. Existing provider
roots mix conventional plugin runtime files, manifests, tests and scripts, with
15 immediate entries including metadata. This is not a claim of repository-wide
structural compliance or approval of those existing exceptions; no unrelated
mass restructuring was performed.

### Disposable integrated rehearsal and honest limits

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace \
  BRANESPACE_DEVELOPMENT_MODE=1 .venv/bin/python -B \
  /private/tmp/branespace-portable-structured-xefvz0zm/rehearse.py
# cwd: shell/web
BRANESPACE_API_TARGET=http://127.0.0.1:8877 \
  npm run dev -- --host 127.0.0.1 --port 5273 --strictPort
```

Actual candidate OpenAI 0.1.32 and Ollama 0.1.16, Memory, Agentic Engine, local
relevance and computer plugins were discovered, installed, activated and
authorized through normal lifecycle/GUI flows in a fresh disposable home.
The synthetic model HTTP server used isolated port 58448. Only the staged
OpenAI transport recipient was redirected before installation; no production
recipient override or paid call was introduced. Synthetic credentials and
content were used. The harness ran two Core lifetimes with the same disposable
home and fixture vault.

Three conversational turns completed: OpenAI observation, restart/recall, and
Memory retention switched to Ollama using System → Modules → Local Vector
Memory. The composer after reload correctly required the changed exact
retention grant. All six Memory outcomes and all six model invocations succeeded.
Recall counts were 0, 1, 1; observation dispositions were retained, declined,
retained. The final Web Shell Operational status dialog showed **No unresolved
observed failures**. This verifies real plugin/lifecycle/protocol compatibility
with deterministic responses, not model quality or vendor availability.

Two indexing episodes still occurred. The first overlapped the intentional Core
restart while background indexing was active. The second, after the next turn,
logged `bound_embedding_preflight_unavailable stage=start_event_unavailable`
at `bound_invocations:211`, `invocation_events:138,195` and
`data_layer.sqlite.transactions.unit_of_work:46` (`BEGIN IMMEDIATE`). That
narrows the failure to write-transaction entry; the locations alone do not prove
the exception kind or who held a competing writer. Receipt recovery subsequently
resolved both episodes. No warning was suppressed, and no uncertain model or
indexing effect was automatically replayed by this change.

Safe identifiers: first job `82257124-e117-4d63-b92b-bc41fc0e44ff`, operation
`6ab11e98-3ba5-4219-b2dc-0b05364c51b2`, failure
`9be3e63f-29a6-4cbc-8476-f721fb891e7f`, observed/updated/resolved sequences
113/115/122; second job `66cd41ae-498d-4be0-9ebe-ea4c9c26c9bc`, operation
`9c976536-8f4f-40eb-992c-54beb18e067c`, failure
`2c209dd0-116f-4aba-a099-e70c40351214`, sequences 162/167/189. The final count
was zero active failures, but the repeated warning remains an unresolved
indexing defect. The 1,832 Ollama `/api/show` requests are also a separate
performance concern. The existing live failed-invocation recovery gap documented
above remains; source changes do not retrospectively resolve that episode.

Evidence is retained under
`/private/tmp/branespace-portable-structured-xefvz0zm/`: baseline failures,
candidate source, original/applied hashes, bounded rehearsal script,
`mixed-lifetime-0.json`, `restart-evidence.json`, `final-live-status.json` and
`mixed-lifetime-1.json`. All agent-created Core, model-fixture and Vite processes
exited; the test tab closed and disposable home was removed.
`lsof -nP -iTCP:8877 -iTCP:5273 -iTCP:58448 -sTCP:LISTEN` found no listeners.
No live home or live service was changed. Provider source versions 0.1.32 and
0.1.16 need normal exact-release activation and current permissions before the
user can use them; restarting Core alone is insufficient. No exhaustive suite,
release artifact rebuild, compatibility repin or qualification was performed.

## 2026-09-24 — SQLite writer / plugin callback lock inversion

**Mode: R&D.** This follows the unresolved `start_event_unavailable` evidence
above. The earlier stack locations did not identify the exception or competing
writer. A disposable real-plugin rehearsal now does: `sqlite3.OperationalError`,
SQLite code 5 (`SQLITE_BUSY`), after 5.179 seconds at `BEGIN IMMEDIATE`.

The conversation held Core's SQLite writer while its exact-currentness check
waited for the process-wide plugin import lock. Background local-vector indexing
held that import lock across its callback and needed Core's writer to record
`model.embedding.started`. Neither side could advance. This was an application
lock-order defect, not evidence of database corruption or missing user approval.
The embedding effect had not started; the indexing receipt path conservatively
reported an unconfirmed outcome. Subsequent receipt reconciliation explains why
the observed indexing issue could disappear later without a user action.

The baseline replay changed thread scheduling only: real callbacks, Core
transactions, provider subprocesses, and SQLite remained in use. Its Web Shell
displayed **Related items unavailable / Outcome unconfirmed**, matching the
reported symptom. Safe stack/class/code evidence is retained in
`/private/tmp/branespace-indexing-contention-20260924/order.jsonl` and
`embedding-failures.jsonl`. The baseline completed eight conversational turns
with two historical operational-failure observations, both eventually resolved.

### Bounded change and challenge review

Sequential preparation, admission, delivery, cancellation, terminalization and
observation now acquire the existing reentrant plugin callback gate **before**
Core's writer. Currentness and callback-delivery locks follow the same order.
The transaction manager still owns begin/commit/rollback and uncertain commit
evidence. Provider effects still execute outside these transactions. No timeout,
permission, exact release/settings check, warning, or effect-retry rule changed.
The application layer composes this ordering; SQL remains in the data layer.
Accepted ADR-016, ADR-123 and ADR-161 govern the affected existing boundaries;
this changes implementation ordering, not authority or state-machine semantics.

An initial attempt to avoid registration inside currentness was discarded: the
real-fixture regression exposed another retained plugin callback through computer
resource resolution. Removing one import call was insufficient. The final fix
keeps the full existing currentness checks and orders their locks consistently.
The review also checked callback delivery against concurrent cancellation and
runtime-scope revocation; these retain their original ownership and fences.

Focused architecture checks exposed pre-existing direct data-layer reads in the
dirty-tree indexing-recovery adapter. They now go through public operational
history and relevance-recovery owner queries, retaining the caller's snapshot.
The recovery algorithm and exact proof requirements are unchanged. Two stale
terminalization fixtures still initialized host fields removed by the existing
callback-protocol extraction; they now construct that protocol and freeze it
through its existing method. Two exact package inventories were brought into
line with the already-present diagnostics and agent-run-policy modules. No
architecture assertion or behavioral assertion was relaxed.

| Sequence / risk | Expected outcome | Result / regression evidence |
| --- | --- | --- |
| Index callback owns import lock; conversation approaches a write transaction; index commits provenance | Conversation waits without Core's writer; both complete | Deterministic real-SQLite regression passes with a 750 ms busy timeout; GUI replay commits indexing start in 4.85 ms instead of `SQLITE_BUSY` |
| Valid currentness, then revoke the exact model grant | Subsequent currentness denies the Run | New live-authority regression passes |
| Valid sealed Run, then disable its agent plugin | Exact Run cannot continue | New lifecycle regression passes |
| Transaction commit outcome is unknown | Preserve the same unknown exception and perform one attempt | New uncertainty regression passes |
| Future sequential write path bypasses the ordering helper | Regression fails before shipping another inversion | AST boundary regression covers all sequential transaction entry sites |
| Callback completion races cancellation; active computer operation or pending approval changes | Existing revocation, delivery and uncertainty rules remain authoritative | Cancellation-currentness, race-classification and Move lifecycle cases pass |
| Existing unknown indexing episode is settled, superseded or explicitly abandoned | Resolve only with owner-defined exact durable proof | Eight relevance-settlement cases pass; owner boundary check passes |
| Promotion occurs between the readiness reader's promoted-generation and active-build lookups | One coherent pending/ready view; never invent a missing index | Real two-connection SQLite regression fails without the snapshot and passes with it |

A second concrete defect was reproduced while checking transient query errors:
readiness read quarantine, the promoted generation and the active build in
separate autocommit observations. Promotion between those reads could combine
"not promoted yet" with "no longer building," falsely classifying an existing
index as unavailable. The read now uses the existing data-layer read-snapshot
boundary. It ends before provider binding or execution, and later authority and
generation revalidation remains in place. The cohesive host-local resolution
logic moved to the existing `query/local_execution.py` owner module to keep
`query/preparation.py` within the invoked skill's source-file size limit.

The regression uses a separate real SQLite writer. With the current rollback
journal, promotion waits until the bounded read snapshot closes; the reader
observes the earlier valid pending build, then the writer promotes successfully.
Removing only the snapshot reproduces `RelevancePreparationUnavailable`.
Missing indexes and lag without a build still return unavailable; frozen effects
still return attention. No failure classification was relabeled indiscriminately.

### Focused verification

Commands below ran from the repository root. Logs are preserved under
`/private/tmp/branespace-indexing-fixed-20260924/`.

```sh
.venv/bin/python -m unittest \
  tests.integration.extensions.runtime_core.test_transaction_currentness -v
# 5 passed, 39.605s; regression-tests.log.

.venv/bin/python -m unittest \
  tests.integration.agents.runs.sequential.execution.test_cancellation_currentness \
  tests.integration.agents.runs.sequential.execution.test_cancellation_race_classification \
  tests.integration.agents.runs.sequential.execution.test_move_lifecycle \
  tests.integration.agents.runs.sequential.execution.test_terminalization \
  tests.integration.agents.runs.sequential.execution.test_session_initialization -v
# Bounded after the current test at 485.640s: 32 ran, 30 passed, two stale-fixture
# errors. The first three modules finished; terminalization was partial and
# session initialization had not started. This is not a full-batch pass.

.venv/bin/python -m unittest \
  tests.integration.agents.runs.sequential.execution.test_terminalization.SequentialAgentTerminalizationTests.test_cancellation_revocation_custody_waits_and_cas_loser_never_signals \
  tests.integration.agents.runs.sequential.execution.test_terminalization.SequentialAgentTerminalizationTests.test_clean_worker_success_atomically_closes_the_aggregate \
  tests.integration.agents.runs.sequential.execution.test_session_initialization -v
# Corrected fixtures: 12 passed, 129.487s; terminal-session-tests.log.

.venv/bin/python -m unittest \
  tests.architecture.application.test_app_service_package_layout \
  tests.architecture.application.test_service_and_cli_layout_boundaries \
  tests.integration.extensions.runtime_core.test_plugin_runtime_import_isolation -v
# 22 ran, 20 passed, two owner/inventory failures described above, 147.067s.

.venv/bin/python -m unittest \
  tests.architecture.application.test_app_service_package_layout \
  tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_operational_recovery_uses_public_relevance_owner_contracts \
  tests.integration.substrate.operational_failures.test_relevance_settlement -v
# 10 ran, nine passed; one further stale inventory found, 14.019s.

.venv/bin/python -m unittest \
  tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_operational_recovery_uses_public_relevance_owner_contracts \
  tests.architecture.application.test_app_service_package_layout -q
# Final corrected boundaries: 2 passed, 0.030s; final-boundaries.log.

.venv/bin/python -m unittest \
  tests.integration.relevance.maintenance.test_indexing_attention_http -q
# Final readiness owner and real HTTP mappings: 11 passed, 15.609s;
# readiness-final-layout.log. Negative control without the snapshot reproduced
# the former unavailable result; readiness-race-negative-control.log.

.venv/bin/python -m unittest \
  tests.architecture.application.test_app_service_package_layout \
  tests.architecture.application.test_service_and_cli_layout_boundaries -q
# Final complete scoped architecture modules: 11 passed, 14.770s;
# final-architecture.log.
```

Ruff `check` and `format --check` pass for all 29 Python files touched by this
slice (the exact list is `source-check-files.json` in the evidence directory).
Structure review found no file over 1,000 lines or touched parent with more
than 15 immediate entries or mixed implementation-file/subpackage contents,
excluding conventional `__init__.py` and generated caches. `git diff --check`
passes. Broader unexecuted terminalization cases, exhaustive product suites and
release qualification are not claimed.

### Disposable real-interface rehearsal and limits

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace \
  BRANESPACE_DEVELOPMENT_MODE=1 .venv/bin/python -B \
  /private/tmp/branespace-indexing-fixed-20260924/rehearse.py
# cwd: shell/web
BRANESPACE_API_TARGET=http://127.0.0.1:8877 \
  npm run dev -- --host 127.0.0.1 --port 5273 --strictPort
```

Normal Web Shell onboarding discovered, installed, activated and authorized
actual OpenAI, Ollama, Memory, Agentic Engine, local-vector relevance and standard
computer plugins in a fresh disposable home. Only synthetic content and a dummy
credential were used. The model server listened on loopback port 51134. As in
the preceding rehearsal, the staged OpenAI transport recipient was redirected
before fingerprinting/activation; production adapters and subprocess transports
remained in the path. No live release or real model service was invoked.

Eight conversational turns completed over four fresh interpreter lifetimes,
including two controlled indexing/conversation overlaps, ordinary turns, and
bookmark reload/reconnection after restarts. Both overlaps showed the
conversation waiting at the plugin gate **without** holding Core's writer;
indexing's real started-event commits took 4.85 ms and 4.38 ms. There were zero
SQLite embedding-start failures and zero operational-failure observation events
throughout the fixed rehearsal, not merely zero remaining active failures.

The final source was loaded in a fresh process after both fixes and the focused
checks. The last conversation completed in 13 seconds; its network trace showed
16 explicit indexing-pending responses followed by two successful related-query
responses, with no 503. The index reached `ready` through canonical revision 16.
The conversation displayed no related-context warning and Operational status
showed **Normal / No unresolved observed failures**. Durable evidence recorded
16 successful Memory outcomes, 16 completed model invocations, 24 successful
query operations and one currently promoted generation. Recall counts were
0 for the first turn and 1 for every later turn, including after restart.

The intermediate lock-order-only candidate still showed a transient related-query
panel under forced scheduling; the browser captured two 503 responses among
indexing-pending responses. Their exact exception chains were not captured at
that moment. The promotion read race was then independently reproduced with
real SQLite and fixed as documented above. This is evidence for two concrete
defects and the final tested sequence; it is not proof that every historical
503 had the same cause. One attempted diagnostic re-arm did not install and
was not counted as a controlled overlap. No unknown operation was replayed.

The many repeated model-catalog observations remain a separate performance
concern (3,885 synthetic Ollama `/api/show` requests across this long interactive
rehearsal, including onboarding, idle polling and restarts). They were not
optimized by weakening currentness. Real vendor latency, all combinations of
plugins/profiles, crash-at-every-instruction recovery, and exhaustive release
qualification remain outside this bounded slice. Existing failure histories in
the user's live home were not inspected, modified or claimed resolved here.

Evidence is retained under `/private/tmp/branespace-indexing-fixed-20260924/`:
`order.jsonl`, transaction diagnostics, focused-test logs, negative control,
`mixed-lifetime-0.json` through `mixed-lifetime-3.json`, final query/projection
outcomes, `verification-summary.json`, source hashes and scoped working-tree
context. The context diff also contains pre-existing edits; it is not an
attribution of all those changes to this slice.

All agent-started Core, model-fixture and Vite processes stopped, and the test
tab closed. The harness's initial directory cleanup encountered intentionally
read-only runtime-artifact directories; owner write permission was restored
only inside its exact disposable root, which was then removed along with the
dummy restart context. `lsof -nP -iTCP:8877 -iTCP:5273 -iTCP:51134 -sTCP:LISTEN`
found no listeners, and `ps -p 2389 -o pid,stat,comm` found no process. The user's
live home and services were left untouched. These Core-only fixes require the
user's next Core restart; no environment reset or plugin reactivation is needed
for this slice. No exhaustive suite, release build, repin or qualification ran.

### User-requested fresh testing reset — 2026-09-24, 12:40 UTC

R&D operations only. With all three development servers already stopped, the
user-authorized reset archived `.branespace-dev`, the local Registry Wrangler
state and Shell Vite cache under
`/Users/ivansivak/Branespace-reset-archives/20260924T124024.065810Z`.
The private archive's manifest records the exact three paths; previous archives,
source changes, dependencies and installed Ollama models were preserved.

Commands and results (all passed):

```sh
bash tools/development/stop-dev-services.sh --dry-run --ports 8774,5173,5179
.venv/bin/python -B /private/tmp/branespace-reset-fresh-20260924.py
.venv/bin/python -B -m branespace doctor --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
.venv/bin/python -B -m branespace onboarding status --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
# In ../branespace_web:
WRANGLER_SEND_METRICS=false CI=1 npm run registry:db:prepare:local
# Back in Core:
bash tools/development/stop-dev-services.sh --dry-run --ports 8774,5173,5179
```

The guarded reset script invokes standard `branespace init`, applying 67 Core
migrations, and verifies home mode 0700. Registry applied all three migrations.
Doctor reports healthy, 30 valid manifests and zero installed, enabled,
activated or runtime-loaded plugins and active grants. Onboarding reports
`needs_setup`, no inference/embedding defaults and no default connections.
Final service inspection found no development servers. The initial sandboxed
process inspection was unavailable; the host-authorized check passed before
mutation. Browser storage remains unchanged: use Core's new trusted launch URL
in a fresh tab. No servers, model calls, product suites or release qualification
were started. Safe reset metadata:
`/private/tmp/branespace-reset-fresh-20260924-result.json`.

### C++ response rejected as an invalid Engine action — 2026-09-24

R&D, after the user's fresh onboarding. The reported conversation was
`2dd0c902-ad3a-4adc-a77d-e2d5d735ad0b`. Read-only data-layer inspection found the
first two turns completed with one model Move each. The next Run
`d5037eb2-133e-414b-896e-0f26afa55ec7` had 55 completed model Moves, one running
model Move and one completed Recall, with no tool Move at observation time.
No live turn, service, grant, configuration or installed artifact was changed.
The user was advised to stop the cycling conversation to avoid further calls.

The installed Engine's `sequential.py` exactly matched the reproduced source
(SHA-256 `8277f9ac7862e9df728f3a3a53938840060d6864b9ffeaea2084e52d34d467c7`).
Its private JSON-framing helper rejected any triple backticks, even inside a
valid JSON string. A normal C++ Markdown code block therefore made a valid
`final` action invalid; the same bug affected tool arguments and completion
review. With no optional `max_moves` configured, malformed-action repair had
no stopping condition. Raw model responses are transient and were not captured
from the user's Run, so this does not establish that every rejected live
response had precisely this content. The installed-code defect and matching
loop are independently reproduced without provider calls.

Fixes are confined to the Agentic Engine sibling repository. JSON decoding now
separates outer framing from string data while preserving duplicate-key,
non-finite-number, closed action-schema and whole-document rejection. One
format-repair attempt is allowed; a second consecutive malformed action fails
without dispatching that action. A valid action resets that local repair
budget. General Move limits, host model-round policy, grants and uncertain-tool
outcomes remain unchanged. Source version is now 0.3.25 because activating
changed bytes under an already activated 0.3.24 would correctly fail closed.
No release artifacts, compatibility pins or canonical evidence were rebuilt.

| Scenario | Expected and observed | Coverage / status |
| --- | --- | --- |
| Plain versus C++ code response | Baseline plain final succeeds in one call; fenced C++ text is rejected until fixture Move limit | Reproduced, `before.txt` |
| Raw / LF-fenced / CRLF-fenced action containing code | Preserve the exact code string, finish in one call, no tool | New `ActionAdmissionTests`, pass |
| Tool argument and finalizer containing code | Dispatch only the valid requested argument once; preserve reviewed final text | New regression, pass |
| Duplicate keys, non-finite values, extra fields, prose and multiple outer fences | Remain invalid; one valid repair can complete | Existing adversarial strategy tests, pass |
| Persistent invalid action, with/without private Move limit | Two model calls, then known failure, no tool effect | New regression and real HTTP/worker rehearsal, pass |
| Valid action between format failures | Repair budget resets without repeating a prior effect | New regression, pass |
| Function-tool policy above 33 rounds / uncertainty | Valid protocol observations can exceed 33 under captured policy; uncertainty still stops | Existing focused class, pass |
| Real 0.3.25 Engine lifecycle + HTTP conversation | Exact user goal with deterministic C++ response completes and is readable through HTTP | Disposable rehearsal, pass; one model Move |
| 0.3.24 → 0.3.25 lifecycle | Install replaces release and clears enablement; explicit enable/activate records both exact versions | Disposable upgrade, pass |

Verification (Core cwd unless stated):

```sh
# In ../branespace_plugins/agentic_engine:
BRANESPACE_REPO=/Users/ivansivak/dev/projects/branespace /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.test_operating_preferences tests.test_sequential_runtime_provider.SequentialWorkerStrategyTests tests.test_function_tool_runtime_provider.FunctionToolStrategyTests
# 57 passed in 0.484 s.
BRANESPACE_REPO=/Users/ivansivak/dev/projects/branespace /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.test_agentic_engine_plugin.AgenticEngineManifestTests.test_root_manifest_registers_composite_and_bounded_agent_providers
# 1 passed.
# Core cwd:
PYTHONPATH=. .venv/bin/python -B /private/tmp/branespace-action-framing-20260924/http_rehearsal.py
# Final 0.3.25 run: 2 scenarios passed in 15.003 s and 15.007 s.
PYTHONPATH=. .venv/bin/python -B /private/tmp/branespace-action-framing-20260924/upgrade_rehearsal.py
# Passed: 0.3.24 and 0.3.25 canonical activation events.
```

The HTTP rehearsal stages and installs the actual Engine, launches its real
worker, uses normal grants and signed HTTP review, and verifies durable Moves
and readable conversation output. Its leaf model/computer are deterministic
conformance providers; it makes no paid or live-provider call. It is not a
Borland compiler test or a model-quality benchmark. Its first attempt waited
for a required explicit construction review; thread evidence identified that
harness omission, which was corrected without changing product consent. The
upgrade harness initially used an incorrect event-type literal; using the
owner-defined constant corrected its assertion. Both failed logs are retained.

The first wider strategy run exposed a stale Core import in a legacy test;
that exact import was corrected. The >33-round fixture formerly used 34
malformed JSON replies to exercise the policy; it now uses valid typed proposal
rejection observations, preserving its original budget assertion. Ruff check
and format check passed for all seven changed Python files; plugin diff-check
passed. Structural review found existing violations (including 30 entries in
`tests` and the 2,281-line legacy strategy test), with no added directory
entries or growth of that file. Changed runtime/test policy files remain
957/144 lines; no exclusions or limits were relaxed. Legacy structural cleanup
remains separate work; whole-repository structural conformance is not claimed.

Safe evidence, exact source hashes and the isolated parser patch are in
`/private/tmp/branespace-action-framing-20260924`. Test-owned workers and
TemporaryDirectory homes were cleaned up. No external listening server or
browser tab was created. Live activation requires separate user approval;
restarting Core alone does not replace its immutable staged Engine. No full
suite or release qualification was run.

## 2026-09-24 — configured setup, plugin replacement, and mounted release recovery

R&D follow-up to the report that refreshing for an Engine update reopened
onboarding and then failed with `runtime_composition_unavailable`. Live
diagnostics were read-only: the lifecycle/event stores showed Engine 0.3.25
enabled and successfully activated at 13:22:35 UTC, following 0.3.24. No live
home, service, release, grant, or model invocation was changed by this work.

The baseline reproduced two defects independently. The Shell treated
`configured` plus any non-ready runtime as incomplete setup. The runtime
expansion fast path tested loaded plugin IDs, without checking whether those
mounted participants still matched canonical lifecycle/activation evidence.
An explicit setup repair could activate a new Engine, retain the old loaded
Engine, and then fail while composing the managed profile. The onboarding
reader made the same ID-only readiness mistake after activation.

The fix keeps configuration completion separate from operational readiness.
Only `needs_setup` automatically opens the wizard; explicit setup and its
failure messages remain available. The runtime owner now uses its existing
canonical currentness check before accepting a no-op or retained-participant
expansion. A known changed participant produces `runtime_restart_required`
before connection/default/profile writes. An unavailable currentness read
remains unavailable. Readiness excludes stale mounted releases and reports the
restart requirement. This enforces Accepted ADR-133/146: onboarding expansion
can add an admitted runtime but cannot replace an already mounted participant.
No hot replacement, authority relaxation, implicit rebind, or automatic command
replay was added.

The browser rehearsal found a third presentation defect: the plugin card
prioritized `runtimeLoaded` over current installation/enablement/activation
and claimed a replacement was activated and loaded before that was true.
Cards and details now use the existing exact runtime-reconciliation proof for
that claim. An activated replacement with a different loaded manifest remains
pending reconnection. Inert plugins such as Core Conversations use the existing
`skipped_no_runtime_entrypoint` evidence and no longer request an impossible
executable-runtime restart.

| Scenario / expected behavior | Observed after fix | Regression / evidence |
| --- | --- | --- |
| Configured home + repair, indeterminate readiness, or pending restart → refresh preserves workspace | Wizard stays closed; genuinely missing defaults still open setup | `OnboardingWizard.interaction.test.tsx`; three failing baseline cases in `shell-before.txt` |
| Configured Engine → newer explicit source → apply → apply again before restart | Both return HTTP 422 `runtime_restart_required`; only completed lifecycle steps are reported; no profile/connection writes after rejection | `test_upgrade_recovery.py`; original identical composition failure in `backend-before.txt` |
| Normal plugin HTTP install → enable → activate with exact expected identities | Setup remains configured; Engine alone is a `runtime_not_loaded` blocker; old mounted identity remains inspectable | `test_plugin_update_keeps_setup_configured_and_reports_restart` |
| Prepared Ollama → newer provider release → prepare again with changed connection settings | Typed restart rejection; prior connection and mounted identity preserved | `test_provider_preparation_reports_restart_without_changing_connection` |
| Restart after Engine activation → inspect saved defaults and runtime | Ready; same sequential profile ID, revision, and model; new mounted identity | Both Engine upgrade integration scenarios |
| Unknown canonical currentness → no-op or readiness inspection | Unavailable, not success or known restart; no replacement loader call for known stale no-op | Focused runtime-owner unit tests |
| Explicit wizard after configured state / immutable artifact drift / typed rejection | Still opens explicitly and preserves owner-defined repair/error explanation | Wizard and bridge regressions |
| GUI release replacement → enable → explicit activation → bookmark reload → Core restart → same bookmark reload | No automatic onboarding; card distinguishes pending old runtime; restart restores exact loaded release and profile availability | Disposable browser observations below; lifecycle-summary tests |

Verification commands from the Core repository (all final results passed):

```bash
.venv/bin/python -m unittest \
  tests.unit.app.services.plugin_runtime.test_onboarding_expansion \
  tests.unit.app.services.onboarding.test_commands -v
# 29 tests, 0.015s

.venv/bin/python -m unittest \
  tests.integration.onboarding.test_upgrade_recovery \
  tests.integration.onboarding.test_first_run_runtime_expansion \
  tests.integration.onboarding.test_onboarding_status -v
# 11 tests, 150.900s; actual supported plugins, disposable homes, loopback fixtures

.venv/bin/python -m unittest \
  tests.architecture.application.test_app_service_package_layout \
  tests.architecture.plugins.test_runtime_activation_boundaries \
  tests.architecture.repository.test_import_and_core_boundaries -v
# 55 tests, 27.792s

npm --prefix shell/web run test:interaction -- \
  src/host/onboarding/OnboardingWizard.interaction.test.tsx \
  src/bridge/onboarding/onboardingClient.test.ts \
  src/host/system/plugins/pluginRuntimeReconciliation.test.ts \
  src/host/system/plugins/SystemPluginsPanel.interaction.test.tsx
# 72 tests passed

npm --prefix shell/web run typecheck
# passed
```

Ruff check and format check passed on the six changed Python files; final
`git diff --check` passed. The skill's unmodified read-only structure checker
passed for all eight affected source/test directories (`structure.json` names
the exact scopes); no structural exemptions were added. Existing unrelated
working-tree changes were preserved. No exhaustive suite, release artifact,
compatibility repin, or qualification gate was run.

The final browser rehearsal used a separate Core on 8886, Vite on 5286, an
ephemeral loopback Ollama catalog fixture, and staged copies of Engine, Ollama,
Memory, local vector relevance, the local computer provider, and inert Core
contracts. The Engine's test release changed from 0.3.25 to 999.0.0 solely
inside that temporary catalog. Browser actions used the normal System menu,
Replace release, Enable, Activate, and Confirm activation. After replacing
the owned Core process, the existing plain session URL reconnected without a
new handoff, retained the profile, and displayed the exact release as loaded.
The fixture had no profile grants, so its normal authorization prompt remained;
no prompt was submitted and no authority was granted during this rehearsal.

Safe evidence and the disposable harness are under
`/private/tmp/branespace-onboarding-upgrade-20260924`. The initial sandbox port
binding restriction was resolved by running the authorized isolated test with
network permission. Backend baseline failure, Shell baseline failures, final
test outputs, structural report, and cleanup report are retained. Browser tab,
both owned Core processes, Vite, local fixture, and temporary home were cleaned
up; no listeners remain on 8886/5286. Live activation was already performed by
the user's wizard attempt; applying the Core fix there still requires the user
to restart their own Core. Paid/live model behavior and managed installed-app
rollover were not exercised in this bounded development-server scenario.

## 2026-09-24 — older development Registry advertisements

Read-only follow-up to the installed-versus-advertised screenshot. The local
source manifests are Ollama 0.1.16 and OpenAI 0.1.32, matching the displayed
installed versions. The sibling Web repository's
`packages/registry-contracts/src/seed.ts` and Registry migration 0002 advertise
both at 0.1.0. Its README explicitly describes a bounded prototype catalog;
Registry startup does not synchronize plugin repositories. The prototype also
uses older identities for Engine and Memory, explaining why only two of seven
installed IDs matched the advertised catalog. No installed release was
downgraded: `checkInstalledPluginRegistryReleases` only reads enabled registry
catalogs and compares exact plugin IDs and numeric version triplets.

`npm --prefix shell/web run test:interaction --
src/host/system/plugins/pluginUpdateCheck.test.ts` passed all four tests.
No product code, live configuration, registry database, package, or service was
changed. The catalog remains a documented prototype integration gap; advertising
current supported releases requires coherent publisher metadata and release
artifacts, not copying installed version labels into the old fixture catalog.

## 2026-09-24 — explicit development Registry catalog and recovery

R&D mode; implementation in the sibling `branespace_web` repository. This
closes the preceding prototype-catalog gap within Accepted ADR-129's inert
metadata boundary and ADR-130's explicit development workspace. No new
architecture decision, remote acquisition, or production publication was added.
The baseline Registry verifier passed despite eight stale prototype releases;
its previous coverage verified protocol shape without actual source coherence.

The new prepare/import commands take an explicit source selection, use Core's
manifest and catalog validators, snapshot only declared files without executing
plugin code, and produce deterministic manifest/package identities. Private
review bundles include source coordinates and are explicitly non-publishable.
Imports use local development D1/R2 only, upload content-addressed packages
before a transactional catalog update, reject changed bytes at an existing
ID/version, and preserve unrelated listings and release history. There is no
startup scan, automatic retry, activation, or implicit settings/permission edit.
Development catalogs fail closed under a production Registry identity or a
non-loopback request origin.

Migration 0004 quarantines eight exact historical prototype package hashes;
it does not delete their evidence or quarantine independently changed releases.
The website now shows real loading/empty/error/retry states instead of a demo
catalog fallback. A separate real-browser defect was reproduced and fixed:
the internal `/index.html` asset request redirected bookmarked plugin URLs to
the homepage. Requesting the canonical internal app document preserves the
requested plugin URL. Missing plugins remain visibly missing.

| Sequence / expected behavior | Actual result | Regression / evidence |
| --- | --- | --- |
| Fresh migrations and existing prototype database → no demo release advertisements | Eight exact demo releases quarantined; unrelated release hashes preserved | Ten focused generator/import tests; original fixtures remain valid in explicit fixture mode |
| Explicit source paths → validate → prepare twice → inspect | Exact IDs/versions; deterministic bytes and digests; no runtime execution | `verify_development_catalog.py`; rejects missing/symlinked artifacts, duplicate IDs, non-publishable flag omission and catalog-invalid manifest names |
| Prepare → local D1/R2 import → Core protocol reads → browser catalog | All seven real plugin snapshots parse through Core; exact manifest and archive digests match; seven correct cards | `final-http-rehearsal.txt`; real Worker on 5189 and CUA observations |
| Identical reimport → newer version → retained prior release | Idempotent import and preserved release history | Focused SQLite tests and actual Wrangler identical reimport |
| Changed bytes under existing version → import | `registry_catalog_conflict`; no partially updated catalog; original seven digests still match | `conflict-import.txt`; actual D1/R2 command rejected, then Core readback passed |
| Valid first SQL write → deliberate later FK failure | Whole D1 batch rolled back; probe row count zero | `late-failure.sql`, `late-failure.txt`, `rollback.txt` |
| Catalog read failure while page open → repair database → Try again | Honest unavailable message; no prototype fallback; homepage and catalog both recovered without reload | Disposable D1 fault/restoration and CUA observations |
| Open current or old bookmark → reload → owned Worker restart → reload | Current Ollama 0.1.16 detail persisted; old slug stayed at its URL with Plugin not found | SEO regression, CUA observations, `restart.txt`, final HTTP rehearsal |
| Development-marked database → production identity or non-loopback origin | Metadata unavailable; health redacted | Extended `verify-core-metadata.mjs` |
| Authorized live Registry refresh → read back history and exact files | Seven current releases; all eight original releases retained unchanged except quarantine status; existing publishers/categories intact | `live-http-verification.txt`, `live-state-verification.json`, backup below |

Commands below ran from the staged Web monorepo unless noted; `EVIDENCE`
denotes `/private/tmp/branespace-registry-alignment-20260924` and `CORE` denotes
`/Users/ivansivak/dev/projects/branespace`:

```bash
"$CORE/.venv/bin/python" -B apps/registry/scripts/verify_development_catalog.py "$CORE"
# 10 tests passed; repeated from the applied repository: 10 passed in 0.503s.

node node_modules/typescript/bin/tsc -b apps/registry --pretty false
# Passed.
npm run build:registry
# Targeted Registry TypeScript/Worker/client verification build passed.
node apps/registry/scripts/verify-core-metadata.mjs
# Passed protocol, origin, health, artifact/manifest, development isolation,
# Core manifest size and bookmarked detail-navigation checks.
node apps/registry/scripts/verify-fixtures.mjs
# All 8 explicitly retained prototype fixtures passed.
node --check apps/registry/scripts/development-catalog.mjs
# Passed.
"$CORE/.venv/bin/ruff" check --no-cache --config "$CORE/pyproject.toml" \
  apps/registry/scripts/development_catalog.py \
  apps/registry/scripts/verify_development_catalog.py \
  apps/registry/scripts/verify_development_http.py
# Passed, using Core's Python 3.14 rules for these Core integration scripts.
"$CORE/.venv/bin/ruff" format --check --no-cache --config "$CORE/pyproject.toml" \
  apps/registry/scripts/development_catalog.py \
  apps/registry/scripts/verify_development_catalog.py \
  apps/registry/scripts/verify_development_http.py
# All 3 files already formatted. An initial invocation without explicit Core
# config used Ruff's default line length and attempted a blocked cache write;
# no source was changed. The explicit configuration above passes.

node apps/registry/scripts/development-catalog.mjs import \
  --core-root "$CORE" --bundle "$EVIDENCE/final-bundle" \
  --persist-to "$EVIDENCE/worker-state"
# Passed with disposable D1/R2; identical reimport also passed.
"$CORE/.venv/bin/python" -B apps/registry/scripts/verify_development_http.py \
  --core-root "$CORE" --bundle "$EVIDENCE/final-bundle" \
  --origin http://127.0.0.1:5189
# All 7 exact identities/manifests/packages passed after restart and conflict.

# Following the user's explicit approval; from the actual Web monorepo:
WRANGLER_SEND_METRICS=false \
WRANGLER_LOG_PATH="$EVIDENCE/wrangler-live-import.log" \
npm run registry:catalog:import:local -- \
  --core-root "$CORE" --bundle "$EVIDENCE/final-bundle" \
  --persist-to /Users/ivansivak/dev/projects/branespace_web/.wrangler/state/registry
# Passed. No Core or Shell restart, home change, activation or model call.
"$CORE/.venv/bin/python" -B apps/registry/scripts/verify_development_http.py \
  --core-root "$CORE" --bundle "$EVIDENCE/final-bundle" \
  --origin http://127.0.0.1:5179
# All 7 exact identities/manifests/packages passed against the live Registry.
"$CORE/.venv/bin/python" -B "$EVIDENCE/verify_live_state.py"
# Passed release preservation, identity/key continuity, SQLite integrity/FKs,
# and all 18 applied-file hashes against the reviewed patch.
```

The live visible versions are Engine 0.3.25, Core Connections 0.1.2, Memory
0.2.4, local macOS Computer 0.3.1, Ollama 0.1.16, OpenAI 0.1.32, and Relevance
0.1.3, under their canonical source IDs. The browser independently displayed
these seven entries and the current Ollama detail after the authorized import.
Registry identity/public-key metadata stayed unchanged. No installed Core
release was replaced; Web Shell **Check for updates** reads the refreshed
advertisements.

Evidence, the reviewed patch, bundle, baseline/applied hashes, and an integrity-
checked online SQLite backup plus SQL dump are retained under `EVIDENCE`.
Wrangler export rejected `--persist-to` before doing work, so the backup used
SQLite's online backup API with a read-only source connection. No active SQLite
file was copied directly. The Web directory has no Git metadata; original-file
hash guards protected against overwriting concurrent work before all 18 reviewed
files were applied. Final applied files match the reviewed staging copy.

The unmodified structure checker passed the five changed leaf directories
(`structure-final.json`): at most 12 entries and 880 source lines. This is a
scoped result, not a monorepo structure-compliance claim. The existing Registry
app root mixes required Vite/npm configuration files and subdirectories; no
new immediate root entries or structural exclusions were added. All owned
Worker processes and browser tabs were closed; ports 5189 and 9230 are free.
The user's Registry remained running and reloaded its changed source normally.

Remaining limits: no production deployment/signing/publication or remote
installation was attempted or qualified; the browse-only installation endpoint
still returns 501. A process kill during a D1 commit was not injected; late-
statement transactional rollback, conflicting import, persisted restart and
browser recovery were tested. Fresh-empty behavior has focused database
coverage, not a separate browser rehearsal. Import snapshots intentionally do
not track later checkout edits automatically. No exhaustive suite, compatibility
repin, canonical release artifact, paid model call, or unrelated live service
operation was performed.

## 2026-09-24 — Follow-up requests after failure and approval presentation

**Mode: R&D.** This follow-up covers the reported missing referent for “Please
try again” and the transient computer-approval warning. It is bounded evidence
for those transitions, not a new qualification of every earlier matrix row.
Evidence directory: `/private/tmp/branespace-conversation-recovery-20260924`.

The baseline deliberately excluded entire failed/cancelled turns from model
context. The transcript retained the original C++ request, but the selected
model context did not. The model's count of selected messages was not evidence
that this particular request was present. The old omission regression passed
before changes (`history-baseline.txt`). The owner explicitly approved retaining
submitted requests from failed/cancelled turns, with fresh exact authorization.

ADR-138 was amended in place, coordinated with ADR-147/159, its current spine
entry, ADR-159's exact companion and the security policy. Selection v2 records
whole eligible turns: completed request/reply pairs and failed/cancelled requests
alone. It preserves numeric limits, order, bounds-before-decode, graph validation,
stop-at-first-overflow, exact model-input lineage and artifact policy. Historical
v1 events and grants retain their original meaning. Current ordinary and
function-tool profile scopes commit the new selection/disclosure identity;
old completed-only grants do not satisfy them. No data migration or plugin
algorithm change is involved.

The approval bridge had two reads: find the live challenge, then ask for its
approval. A Run can settle between them. A deterministic fixture reproduced an
obsolete `unavailable` result after the challenge had disappeared. The bridge
now rechecks the challenge once, read-only, and accepts only authoritative
absence as resolution. An active/unreadable challenge remains unavailable;
`outcome_unknown` is never cleared by this reconciliation. A separate stale-poll
race could re-enable controls during a decision: responses are now fenced by
request identity, abort state and the in-flight decision. No effect is retried.

The presentation uses the shared `UiAlert` above the composer, with standard
button variants, rather than a screen-covering bespoke card. A transient query
issue does not claim “Approval needed” or steal focus. Exact pending approvals
retain details, once-only buttons, attention and focus. The dock remains outside
the reader/composer areas hidden by full spatial mode. The historical browser
request trace was unavailable, so the reproduced race is a supported cause of
flashing, not proof of the exact cause of every earlier flash.

| Scenario | Expected / actual | Regression and evidence |
| --- | --- | --- |
| Completed → failed → cancelled → unknown → restart → next request | Completed pair plus failed/cancelled user text; no unfinished output or unknown turn. Passed, including exact invocation-input relations. | `test_worker_retains_failed_and_cancelled_requests_across_restart_with_exact_lineage`; `restart-context.txt`. |
| Function-tool profile after failed request | Prior user request reaches canonical preparation; current goal stays exact; no provider call during preparation. Passed. | `test_failed_request_is_retained_in_function_tool_context`; `function-failed-context.txt`. |
| Old grant → current disclosure → explicit fresh grant | Denied before model callback with old grant; explicit new authorization recovers. Passed. | `test_old_completed_only_grant_cannot_disclose_terminal_requests`; `context-integration.txt`. |
| Legacy readback, malformed metadata, limits and corrupt graphs | Historical meaning preserved; mixed policies, injected content, invalid states/order/identities and overflow rejected. Passed. | `final-contracts.txt`; the other six worker-history scenarios passed in `context-integration.txt`. |
| Approval read overlaps Run settlement | Fresh absence resolves obsolete unavailability; active and uncertain outcomes stay visible; zero decision writes. Passed. | Three parameterized bridge cases; red evidence `approval-race-before.txt`, final `shell-final-tests.txt`. |
| Poll resolves after approval submission | Cannot re-enable or resubmit an in-flight decision. Passed; exact pending recovery and unknown-decision behavior still pass. | `computerApproval.interaction.test.ts`; final Shell log. |
| Unavailable/pending approval in conversation and full spatial mode | Shared inline alert, no speculative focus; pending buttons accessible. Passed at desktop and 390×844, including actual pointer hit-testing and clicks above the spatial layer. | Browser fixture `approval-rehearsal.html` under the evidence staging tree; `integrated-browser-observations.json`. |
| Fresh real-plugin onboarding → cancellation → reload → explicit retry | Normal lifecycle/grants, same bookmarked session, cancelled request reaches real adapter and retry completes. Passed. | `integrated-durable-evidence.json`, `integrated-provider-counters.json`, browser observations. |

The disposable rehearsal staged actual Engine 0.3.25, Ollama 0.1.16, Memory
0.2.4, Relevance 0.1.3 and local macOS Computer 0.3.1 with Core contract plugins.
Web onboarding performed installation/activation/configuration and separate
profile/relevance/indexing authorizations. Only the model HTTP peer was a
deterministic local fixture; no paid API, user conversation content, real
computer command or live Registry mutation was involved. Source manifest
identities are recorded in `integrated-source-catalog.json`.

An initial fixture HTTP 400 produced an `outcome_unknown` turn, not the assumed
`failed` classification. That evidence was retained; the next controlled turn
was explicitly stopped through the normal UI. After reload, “Please try again”
selected exactly the cancelled request, without assistant output or the unknown
turn. The real Ollama adapter received both synthetic markers and returned a
completed response. A further normal turn completed with 28 HTTP approval
responses, all `none`, and no warning in the observed UI. This verifies transport
and context composition, not a stochastic model's interpretation of the request.

Verification commands and outcomes (from Core root unless a directory is named):

```sh
EVIDENCE=/private/tmp/branespace-conversation-recovery-20260924
.venv/bin/python -m unittest \
  tests.unit.agents.runs.test_context_selection_event_schema \
  tests.unit.agents.runs.test_conversation_history_authority \
  tests.integration.agents.sessions.test_conversation_history_limits \
  tests.contract.tools.agent.test_binding_authority \
  tests.architecture.conversations.test_accepted_durable_agent_session_adr \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata -v
# 76 passed in 0.474s; final-contracts.txt.
.venv/bin/python -m unittest \
  tests.integration.agents.session_workers.test_conversation_history.DurableAgentSessionWorkerTests.test_worker_retains_failed_and_cancelled_requests_across_restart_with_exact_lineage -v
# 1 passed in 12.621s; restart-context.txt.
.venv/bin/python -m unittest \
  tests.integration.agents.function_tool_preparation.submissions.test_turn_context \
  tests.integration.agents.function_tool_preparation.submissions.test_context_currentness -v
# 10 passed in 137.944s before adding the following case; function-context-tests.txt.
.venv/bin/python -m unittest \
  tests.integration.agents.function_tool_preparation.submissions.test_turn_context.FunctionToolTurnContextTests.test_failed_request_is_retained_in_function_tool_context -v
# 1 passed in 13.446s; function-failed-context.txt.

# From the isolated, subsequently hash-matched shell/web staging tree:
npm run test:interaction -- \
  src/bridge/agents/runControlsClient.test.ts \
  src/bridge/agents/agenticSessionClient.test.ts \
  src/modules/agentic/sessions/computerApproval.interaction.test.ts \
  src/host/permissions/FunctionToolGrantPanel.interaction.test.tsx \
  src/host/onboarding/OnboardingWizard.interaction.test.tsx
# 285 passed, 5 files, 4.97s; shell-final-tests.txt.
npm run typecheck
# Passed; shell-typecheck.txt.
# From the applied working tree, after the final spatial CSS correction:
npm run test:interaction -- src/modules/agentic/sessions/computerApproval.interaction.test.ts
# 19 passed in 4.10s; approval-final.txt.

# Real HTTP/Web Shell rehearsal, both stopped after browser verification:
PYTHONPATH=. .venv/bin/python "$EVIDENCE/browser_rehearsal.py" \
  --port 8879 --shell-url http://127.0.0.1:5275/
# From the staged shell/web directory:
BRANESPACE_API_TARGET=http://127.0.0.1:8879 npm run dev -- --port 5275
```

Earlier focused grouping ran the entire worker-history module, context-event
integration, conversation-history egress-authority module, and the two
function-tool modules above: 23 tests, 400.626s. Six worker cases, the metadata
case and all five egress cases passed. One newly written lineage assertion used
the wrong target identity, and ten socket fixtures lacked sandbox loopback
permission. The assertion was corrected to the actual model-terminal event;
the failed cases were rerun successfully as listed above, with loopback access
for the fixtures. The whole long grouping was not repeatedly rerun.

The initial architecture grouping was:

```sh
.venv/bin/python -m unittest \
  tests.architecture.conversations.test_accepted_durable_agent_session_adr \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.repository.test_project_metadata -v
```

It ran 113 tests; two amendment line-budget failures were fixed and their checks
passed in the final command. Three unrelated existing metadata failures remain:
`Pillow>=12.3,<13` is present in project dependencies but absent from release
support's server/dev requirement tuples. No dependency or release pin was
changed. Import/Core boundary checks passed. This is not a fully passing
repository metadata gate or release qualification.

Ruff check passed on the 20 Python paths listed in `changed-files.json`; Ruff
format check passed on 19. The excluded `test_project_metadata.py` has one
pre-existing unrelated line-wrap difference, recorded in
`ruff-format-before.txt`. The unmodified skill structure checker passed all 19
affected leaf scopes (`structure-final.json`); no structural exceptions were
added. `git diff --check` passed. Final review checked authority/version
separation, unknown-effect preservation, selection bounds, graph provenance,
stale polls, pending decision buttons, disposal and full-spatial accessibility.

The final challenge pass found a stacking-context regression that DOM presence
alone could not detect: the spatial outlet at z=4 covered the approval dock's
parent at z=1. A browser fixture using the real spatial stylesheet reproduced
the intercepted click. Full-spatial mode now raises the approval layout above
that outlet, with pointer events passing through outside the notice. Desktop
and narrow hit-tests reached the actual button, clicks reached its fixture-only
handler, and the spatial surface remained the hit target outside the notice.
The affected layout directory also passed the structure checker after this
last change (`structure-workspace-final.json`).

The 12 reviewed Shell files were applied only after matching their saved
working-tree hashes, then verified byte-for-byte against the tested staging
copy. Other dirty-tree work was preserved. User activation requires a Core
restart, Shell reload and fresh exact profile authorization. No live home,
permissions, releases or running Core were changed by this work.

Owned browser tabs and the disposable Core/model fixture/Vite processes were
closed. Ports 8879, 5275 and 53905 are free; the temporary home was removed by
fixture cleanup. Safe logs, synthetic selection metadata and fixtures remain in
the evidence directory (`cleanup.json`). No exhaustive suite, repinning, release
artifact build, paid model test or production qualification was performed.


### User-requested fresh onboarding reset — 2026-09-24, 16:16 UTC

R&D operations only. After host-side checks confirmed no listeners on 8774,
5173 or 5179 and no open files under the reset targets, the guarded reset
archived the dev home, local Registry state and Shell Vite cache (three existing
paths) under `/Users/ivansivak/Branespace-reset-archives/20260924T161602.351361Z`.
The private archive manifest identifies each path. Source and previous archives
were preserved. Browser storage was not modified; use the new trusted Core
launch URL in a fresh tab.

Commands and outcomes:

```sh
.venv/bin/python -B /Users/ivansivak/dev/projects/branespace_web/apps/registry/scripts/development_catalog.py --verify /private/tmp/branespace-registry-alignment-20260924/final-bundle
.venv/bin/python -B /private/tmp/branespace-reset-onboarding-20260924.py
# From ../branespace_web:
WRANGLER_SEND_METRICS=false CI=1 WRANGLER_LOG_PATH=/private/tmp/branespace-reset-onboarding-registry.log npm run registry:catalog:import:local -- --core-root /Users/ivansivak/dev/projects/branespace --bundle /private/tmp/branespace-registry-alignment-20260924/final-bundle --persist-to /Users/ivansivak/dev/projects/branespace_web/.wrangler/state/registry
# From Core:
.venv/bin/python -B -m branespace doctor --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
.venv/bin/python -B -m branespace onboarding status --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
lsof -nP -iTCP:8774 -iTCP:5173 -iTCP:5179 -sTCP:LISTEN
```

Verification/import/reset/status commands succeeded. Core applied 67 migrations;
home mode is 0700. Doctor reports healthy, 30 valid discovered manifests, zero
installed/enabled/activated/runtime-loaded plugins and zero active grants.
Onboarding is `needs_setup`, with no model defaults or provider connections.
Registry applied four migrations and imported the seven previously reviewed
snapshots with exact bundle verification; no artifacts were rebuilt. Final
`lsof` returned 1 with no listeners. No servers, model calls, product suites or
release qualification were started. Reset metadata is stored at
`/private/tmp/branespace-reset-onboarding-20260924-result.json`.

### Metadata-sized long-text embeddings — 2026-09-24

R&D, not release qualification. This slice follows the clean-home test with CRM,
ERP and another plugin activated. Safe evidence and disposable fixtures are in
`/private/tmp/branespace-indexing-activation-20260924`. The live home was inspected
read-only through data-layer APIs; no live service, grant or activated release was
changed, and no paid model was called.

**Observed cause.** CRM job `3f6a302e-46c8-494f-bb28-a8e10454991f` and ERP job
`1b4e8bce-8536-4786-8dad-93a17bb1943f` promoted successfully. Conversation indexing
failed in job `de8e6889-c806-46c1-8406-0262c1f9db63`; an explicit rebuild later
failed in `289751e3-1451-4cc8-a6c2-c64ff5619347`. Their embedding failures match
Ollama HTTP 400 entries at 16:35:15 and 16:38:01 UTC. The selected
`nomic-embed-text-v2-moe:latest` advertises a 512-token context and 768 dimensions.
The failed assistant message had 6,127 characters, 6,131 UTF-8 bytes and 667
whitespace-separated words. The adapter submitted entire messages with truncation
disabled. A synthetic 20-word request succeeded; 600 words reproduced Ollama's
explicit context-length rejection. This evidence identifies a long-input defect,
not a missing grant or a CRM/ERP activation failure.

The transport's sanitized error loses that native diagnostic. Since dispatch had
begun, Core conservatively preserved an unknown outcome. A native batch may have
partially executed; this fix does not relabel, erase or automatically repeat the
old operation. Evidence: `live.json`, `events.json`, `model-failures.json`,
`input-lengths.json`, `model-show.json`, `length-probe.json`. Private conversation
text was not copied into the evidence artifacts.

**Decision and fix.** The owner selected complete-text chunking, explicitly
requiring capacity from model metadata. ADR-081 and the Current Decision Spine
record the bounded preprocessing amendment. Ollama source 0.1.17 reads
`model_info[architecture + ".context_length"]`; there is no model-name table or
universal 512-token chunk size. Without a tokenizer API, it conservatively budgets
UTF-8/normalization expansion and reserves 32 units for framing. Every original
character is included, native truncation is disabled, and `num_ctx` reflects the
advertised capacity. Unsupported capacity metadata fails closed.

Every chunk contributes to one weighted, normalized vector per original input.
This preserves the existing embedding contract and all-text processing; it is not
separate passage retrieval or a ranking-quality guarantee. The versioned recipe
and capacity become part of the exact preprocessing identity. Core, Memory and
relevance receive no provider-specific chunk algorithm. Batches recheck authority
and connection identity, share one invocation deadline, preserve known token usage,
and stop without partial success or retry after a failure.

| Scenario | Expected and observed | Coverage/evidence |
| --- | --- | --- |
| 512 vs 8,192 metadata for the same arbitrary model name | Smaller model splits; larger model keeps the same 600-word input whole | Provider chunk regression |
| Unicode, normalization expansion, multiple input ordering | Concatenated chunks exactly reconstruct each input; every tail contributes | Provider chunk regression; real local Ollama |
| Missing/malformed capacity or changed sealed capacity | Reject before embedding; never guess or silently rebind | Provider chunk regression |
| Legacy preprocessing identity | Reject rather than mix old/new vectors | Provider chunk regression |
| Later native batch fails, grant is revoked, or deadline expires | No next batch, no replay and no partial vector result | Provider chunk regression |
| Actual installed Ollama model | English and Unicode long inputs produce two valid 768-dimensional vectors | `check_real_provider.py`, `real-provider.json` |
| Fresh Web Shell onboarding, long replies, Memory and second turn | Actual plugins load normally; two turns complete; index promotes through revision 4; no active failure | `rehearse.py`, `rehearsal-state-final.json`, `browser-rehearsal.json` |
| Browser reload | Two exchanges survive; Ready; Operational status Normal with no unresolved failures | Browser rehearsal |

The first browser rehearsal processed each long reply in 15 native inputs. It
preceded the final deadline tightening. The final adapter then passed the actual
local Ollama check again, and the final source was byte-verified after guarded
application to `../branespace_plugins/provider.ollama`. Source backups and hashes
are retained under the evidence directory. A final browser pass below exercises
the exact applied runtime bytes as well.

**Focused verification commands and results.** From the provider checkout, with the explicit Core interpreter and import path:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.test_embedding_runtime tests.test_provider_options tests.test_embedding_chunks tests.test_token_usage tests.test_registration -q
PYTHONPATH=/Users/ivansivak/dev/projects/branespace /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest tests.test_inference_runtime tests.test_function_tools tests.test_structured_outputs -q
```

Both passed: 45 tests each. The latter initially hit two sandbox loopback-bind
errors; the authorized host execution passed all 45 with no skips. From Core:

```sh
.venv/bin/python -B -m unittest tests.integration.onboarding.test_first_run_runtime_expansion.FirstRunRuntimeExpansionTests.test_blank_http_node_prepares_ollama_and_discovers_models_without_restart tests.integration.onboarding.test_first_run_runtime_expansion.FirstRunRuntimeExpansionTests.test_stopped_cli_apply_completes_standard_configuration_before_restart -q
.venv/bin/python -B -m unittest tests.architecture.models.embedding.test_bound_model_embedding_architecture tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata -q
```

Passed 2 lifecycle tests (31.349 s) and 8 focused architecture/ADR checks. Provider
and Core changed Python paths passed Ruff check and format check. Both repository
diffs passed `git diff --check`. An additional provider-boundary architecture run
had one pre-existing failure: `systemSurfaceFixtures.tsx` contains a concrete
OpenAI provider identity. It was not modified or hidden. The unmodified skill
structure checker found the provider's existing mixed root layout and 1,190-line
release verifier; no exemptions were added. Changed Python files stay below
1,000 lines (largest: 981); the provider directories remain at most 14 entries.
This is not a fully passing repository-wide architecture or structure gate.

**Recovery and limits.** Source 0.1.17 must be installed/activated through normal
lifecycle operations. Review changed exact embedding/profile bindings and grants,
then explicitly resolve the frozen indexing job and rebuild affected indexes.
Restart alone does not upgrade an activated plugin. This investigation neither
repeated the user's uncertain operation nor proved its original provider effect.
The chunk budget is conservative rather than an exact tokenizer guarantee. The
8,192-token case is deterministic fixture coverage; actual-model evidence here
is for the installed 512-token model. Passage retrieval quality, other providers'
long-input policy, image embeddings and permissions embedded in plugin details
remain outside this slice. No exhaustive verifier, compatibility repin, Registry
artifact rebuild or release qualification was run.

**Final integrated pass.** Repeated the disposable browser workflow after all
runtime changes passed. Every loaded provider artifact matched the applied source
(`final-loaded-bytes.json`, runtime artifact directory
`cb05e02802176b00bc9771ab1b20050830fa4dd5f7b15353eedbcff869d2314c`). Used Core
8881, Shell 5277, model fixture 50887 and a fresh temporary home. Both submitted
questions exceeded 600 words and both replies contained 804 words. The native
embedding batches were `[1, 22, 8, 22]`: Memory retention, first message pair,
long follow-up query, second message pair. The generation promoted through
revision 4 with complete coverage and zero active failures
(`final-rehearsal-state.json`). The loopback fixture rejects an over-512-word
native input, so sending an unpartitioned question or reply cannot pass this
scenario. This is real-plugin protocol/lifecycle integration, not model-quality
coverage; the independent actual Ollama test supplies real-model evidence.

Rehearsal launch commands, from Core and Shell respectively:

```sh
PYTHONPATH=. .venv/bin/python -B /private/tmp/branespace-indexing-activation-20260924/rehearse.py --port 8881 --shell-url http://127.0.0.1:5277/
BRANESPACE_API_TARGET=http://127.0.0.1:8881 npm run dev -- --host 127.0.0.1 --port 5277 --strictPort
```

Final reload confirmed Ready, two exchanges, Operational status Normal and
“No unresolved observed failures” (`final-browser-rehearsal.json`). The final
run used the actual Agent/Memory/relevance plugins, including successful Memory
retention and recalled Memory on the second turn. Existing unknown-outcome
recovery was not exercised against the live job. In-flight process termination,
a tokenizer-exact proof and retrieval-quality benchmarking are not claimed.

Cleanup succeeded: owned Core/Vite sessions exited, both test tabs closed, all
three temporary homes were removed, and `lsof` found no listeners on the five
owned ports 8881, 5277, 50887, 52983 and 52388 (`cleanup.json`). Safe synthetic
fixtures and metadata evidence remain in the private temporary evidence directory.

### Plugin lifecycle admission during agent activity — 2026-09-24

R&D, not release qualification. The user explicitly accepted refusing plugin
installation while agents are working. Scope includes install/replacement,
enable, disable and activation through the running Core's HTTP interface.
Evidence: `/private/tmp/branespace-plugin-activity-20260924`.

**Baseline and interpretation.** Read-only inspection of the live event ledger
showed MCP installation at 16:30:49.980 UTC, model completion at 16:30:53.450,
MCP enablement at 16:30:57.179, sequential `worker_failed` settlement at
16:30:58.201 and MCP activation at 16:31:02.381. Run
`1e254232-6dd0-4c9c-b9e5-80aa924898dd` retained a completed prefix of three
Moves and proven worker termination, without a tail intent. This establishes
overlap, not the worker's exact failure cause. The existing lifecycle commands
had no admission check against current agent activity.

**Implemented.** The application composition root shares one process-local
admission gate across HTTP lifecycle commands and every supported HTTP agent
submission/start family. It covers synchronous direct and Memory-aware Runs,
sequential execution lanes (including response construction), ordinary durable
turns and function-tool turns. A pending-turn read stays behind the data layer;
the gate closes the pre-persistence race and stays held through lifecycle
staging, migrations, publication and readback. Cancellation intent does not
release running work. An unreadable activity projection refuses the change.

Busy commands return a definite, no-store HTTP 422 with the allowlisted code
`plugin.agent_activity`. The Shell maps it to a fixed explanation in the
existing plugin-detail alert and releases its exact reconciliation hold without
rollover or automatic retry. The safe error parser still rejects arbitrary
response text. ADR-040, ADR-164, the register and security policy describe this
bounded host admission rule; kernel/provider contracts and grants are unchanged.

Review caught a potential permanent lockout: interrupted historical Run rows can
remain nonterminal after their workers are gone. Direct activity therefore uses
the executing host counter, while background activity uses durable pending turns
and their existing startup reconciliation. Historical evidence is neither
rewritten nor replayed. A regression preserves a historical running Run and its
events while allowing an idle host's lifecycle command.

| Scenario | Expected and observed | Regression/evidence |
| --- | --- | --- |
| Agent admitted before its durable turn exists | Lifecycle command refused before dispatch | Process-counter test |
| Plugin command admitted first | New agent waits until the complete command returns | Deterministic two-thread ordering test |
| Queued/running/cancellation-requested turn | All remain busy; restart settlement retains unknown outcome and permits idle management | Durable session-service test |
| HTTP client cancels an executing direct Run | Lifecycle gate remains busy until the shielded worker settles; one invocation | Actual app command plus ASGI cancellation test |
| Unreadable activity state | Refuse without dispatch; recover when readable | Admission failure fixture |
| Install/enable/activate/disable while busy | HTTP 422; lifecycle catalog/events unchanged; no rollover; explicit idle retry succeeds | HTTP lifecycle regression, all four phases |
| Real HTTP error body through Shell parser | Known bounded code becomes explanatory error; reconciliation preserves active generation | Client, controller and dialog tests |
| Two tabs: running actual Agent + MCP install | Busy alert, Installed: No; original turn completes once; explicit idle retry returns 200 | Final browser rehearsal and request trace |
| Same tabs: second turn + MCP enable | Busy alert, remains disabled; second turn completes once; explicit idle retry returns 200 | Final browser rehearsal and request trace |

**Integrated rehearsal.** Actual source plugins: Agentic Engine 0.3.25, Ollama
0.1.17, Memory 0.2.4, relevance 0.1.3, local computer 0.3.1 and MCP 0.1.4.
Normal browser onboarding and separate exact authorizations preceded two turns.
A loopback Ollama protocol fixture held the first model response; no paid or
live model endpoint was used. The second enable attempt was rejected while its
turn was pending, before the fixture response hold. Both turns completed, Memory
retention/recall ran, and the browser reported Operational status Normal.
The trace is exactly install 422, install 200, enable 422, enable 200. Durable
MCP events contain one installation and one enablement, both after the relevant
turn completed. Successful enablement correctly retains development-server
restart guidance; the busy refusal does not show that guidance.

```sh
PYTHONPATH=. .venv/bin/python /private/tmp/branespace-plugin-activity-20260924/rehearse.py --port 8884 --shell-url http://127.0.0.1:5280/
# From shell/web:
BRANESPACE_API_TARGET=http://127.0.0.1:8884 npm run dev -- --host 127.0.0.1 --port 5280 --strictPort
```

The browser used two disposable tabs on Shell 5280, Core 8884 and fixture 64875.
`requests.log`, `after-run.json`, `final-browser-rehearsal.json` and
`cleanup.json` contain safe metadata. An initial, untraced rehearsal on
8882/5278 entered unknown-response recovery despite no observed MCP mutation;
its failed result is preserved in `first-rehearsal.txt` and `while-busy.json`.
It was not reproduced in the two traced operations. Its precise transport cause
is unresolved; the later error-code mapping is not claimed to explain it.
An intermediate onboarding run on 8883/5279 was stopped before the scenario
because source editing reloaded Vite. No uncertain lifecycle effect was replayed.

**Focused verification.** Commands from Core unless otherwise stated:

```sh
.venv/bin/python -m unittest tests.integration.extensions.lifecycle.test_plugin_command_admission tests.integration.extensions.lifecycle.test_http_plugin_lifecycle.HttpPluginLifecycleRouteTests.test_busy_refusal_is_pre_effect_for_every_phase_and_explicit_retry_succeeds -q
# 11 passed, 87.294 s, including the historical-run recovery correction.
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries tests.architecture.plugins.test_runtime_activation_boundaries tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests tests.integration.agents.runs.lifecycle.test_http_routes.HttpAgentRunTests.test_server_command_forwards_its_sealed_startup_runtime_generation tests.integration.agents.runs.lifecycle.test_http_routes.HttpAgentRunTests.test_typed_request_completes_once_and_duplicate_omits_transient_response tests.integration.agents.runs.lifecycle.test_http_routes.HttpAgentRunTests.test_http_task_cancellation_does_not_stop_or_redispatch_model_only_work -q
# 61 passed, 41.756 s.
.venv/bin/python -m unittest tests.architecture.application.test_app_service_package_layout.ArchitectureBoundaryTests.test_app_services_use_explicit_package_layout tests.architecture.plugins.test_runtime_activation_boundaries.ArchitectureBoundaryTests.test_lifecycle_busy_admission_is_explicit_and_not_a_cross_process_claim tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests -q
# 5 passed after relocating the new ADR assertion to the cohesive plugin test
# module, preserving the repository metadata module's 1,000-line limit.
# From shell/web:
npm run test:interaction -- src/bridge/plugins/pluginLifecycleClient.test.ts src/bridge/authority/managedRuntimeReconciliation.test.ts src/host/system/composition/SystemProfileMutations.interaction.test.tsx
# 49 passed, 4.89 s. Client tests rerun after formatting: 16 passed.
npm run typecheck
# Passed.
```

Changed Python paths passed Ruff; the final diff passed `git diff --check`.
The two new modules' directories have 5 and 8 source entries; the lifecycle test
directory remains at 15. No source file changed by this slice exceeds 1,000 lines.
ADR-164 remains within its stricter 300-line check. Existing mixed repository
roots and the long historical documentation ledger were not reorganized.

A broader initial 89-test architecture/metadata run exposed three existing
release-input failures: Python/project metadata and server/dev dependency checks
expect dependency bounds that omit the current `Pillow>=12.3,<13`. This slice
did not change those dependencies or repin qualification inputs. An initial
ADR-164 length failure was corrected and its focused checks now pass.
This is not a clean release-qualification result.

**Limits and cleanup.** The guard applies to agent work admitted through this
Core; concurrent CLI administration of the same home is not protected by this
process-local gate. No hot reload or worker migration is introduced. Existing
profile/currentness checks and supervised rollover rules still apply after an
admitted lifecycle change. Provider-quality testing, exhaustive interleavings
and live reproduction of the original worker crash are not claimed. Restart
Core and refresh the Shell to use the fix; no environment reset or plugin
release activation is required for this Core/Shell change.

All owned Core/Vite processes exited, temporary homes were removed and test tabs
closed. No listeners remained on the owned ports checked in `cleanup.json`.
The live home, Registry and running user services were not changed. No release
artifact, compatibility lock or canonical qualification evidence was rebuilt.

### Development restart message versus installed recovery — 2026-09-24

R&D inspection, no product-code change. The reported Ollama replacement message
matches the direct `branespace serve` + Vite development topology. Its Core has
no rollover requester, so the HTTP projection returns
`manual_development_restart`. Durable browser pairing does not create a process
supervisor. This is the explicit current ADR-164 fallback, not the installed
application's normal update flow.

The installed `shell launch` path composes a private rollover requester into its
Core child. A proven runtime-changing lifecycle result returns
`managed_reconnect`; response finalization requests orderly shutdown; the
supervisor replaces the child pair on retained listeners. The Shell renews
binding-backed authority and verifies the new runtime generation before claiming
completion. Exact lifecycle and permission requirements remain separate; a
restart does not implicitly activate a replaced release or grant new access.

Rechecked the current implementation with:

```sh
.venv/bin/python -m unittest tests.integration.extensions.lifecycle.test_http_plugin_lifecycle.HttpPluginLifecycleRouteTests.test_release_replacement_requests_one_managed_reconciliation tests.unit.app.runtime.test_web_shell_supervisor.WebShellSupervisorTests.test_supervised_core_returns_private_rollover_exit_code_after_request tests.unit.app.runtime.test_web_shell_supervisor.WebShellSupervisorTests.test_only_private_core_rollover_exit_uses_free_first_restart_attempt tests.unit.app.runtime.test_web_shell_supervisor.WebShellSupervisorTests.test_failed_planned_restart_uses_ordinary_budget_after_free_attempt tests.unit.app.runtime.test_web_shell_supervisor.WebShellSupervisorTests.test_failed_planned_restart_stops_after_free_attempt_and_full_crash_budget -q
# 5 passed, 11.955 s.
# From shell/web:
npm run test:interaction -- src/bridge/authority/managedRuntimeReconciliation.test.ts src/host/system/plugins/pluginRuntimeReconciliation.test.ts
# 47 passed, 1.48 s.
```

These are focused HTTP, supervisor and Shell regressions, not a new packaged
real-process rehearsal or release qualification. No live home, plugin, Registry,
Core or Vite process was changed, and no release artifact was built. The manual
message should remain truthful for the developer-owned direct process; ordinary
installed updates use managed reconnection.

### Unified conversation indexing recovery — 2026-09-24

R&D, presentation-only correction. Baseline source and the existing SurfaceHost
regression confirmed that owner-reported `needsReindex` rendered a top-level
banner, while confirmed related-item failures rendered a separate alert above
the composer. A rebuild requirement and a failed lookup may share a cause, but
neither proves the other; Memory and relevance also have independent owners.
No new live-home diagnosis or backend failure fix is claimed in this slice.

The conversation now owns one standard feedback notice. It combines the index
count and review action with the spatial module's existing retrieval warning and
recovery controls through a disposable same-realm presentation outlet. It stays
available on empty conversations and with the spatial enhancement disabled.
Controls retain identity during polling. Removing one owner's warning cannot
clear the other's state. No authority, maintenance scheduling, provider policy,
or durable state contract changed.

The challenge review caught a recovery scope edge: an index with an unknown
outcome need not have `needsReindex=true`. When a related-context warning is
present, the unified review therefore includes relevance inspection as well as
affected indexes, rather than losing the narrower review action. It does not
make an unknown-outcome index restartable or repeat any operation.

| Scenario | Expected and actual result | Evidence / coverage |
| --- | --- | --- |
| Four rebuild requirements plus failed conversation/record lookups | One standard alert immediately above the composer, with count, failure text and recovery actions | Real browser fixture using current workspace DOM, SpatialChrome, shared notice, controller and IndexingDialog; screenshot in task |
| Review then Later | Lists all four sources; no starts; focus returns to review | Browser UI `Starts: 0`; SurfaceHost and composed workspace regressions |
| Lookup recovers first | Reindex count/action remain | Browser Try again and WorkspaceIndexingRecovery regression |
| Indexes recover first | Lookup failure and Try again remain until their own recovery | Browser deterministic owner update and WorkspaceIndexingRecovery regression |
| Empty conversation; spatial off/on/off | One index notice remains at composer | Composed workspace regression, including listener cleanup |
| Spatial placement and disposal | Shared alert moves with presentation and returns to composer; index notice survives | Browser fixture placement/disposal transition; existing spatial/workspace tests |
| Rebuild required alongside unrelated unknown-outcome index | Combined review includes the unknown-outcome index without starting it | SurfaceHost regression with `needsReindex=false`, `canReindex=false`, `state=outcome_unknown` |

Exact verification (Shell commands run from `shell/web`):

```sh
npm run test:interaction -- src/host/app/SurfaceHost.interaction.test.ts src/host/workspace/composition/WorkspaceSemanticNavigation.interaction.test.tsx src/host/workspace/composition/WorkspaceIndexingRecovery.interaction.test.tsx src/modules/spatial/workspace/module.interaction.test.ts src/host/indexing/IndexingDialog.interaction.test.tsx src/host/indexing/MemoryIndexing.interaction.test.tsx src/modules/spatial/records/domainRecordSpatial.integration.test.ts src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx
# 71 passed, 8 files, 3.82 s.
npm run test:interaction -- src/host/app/SurfaceHost.interaction.test.ts src/host/workspace/composition/WorkspaceIndexingRecovery.interaction.test.tsx src/host/workspace/composition/WorkspaceSemanticNavigation.interaction.test.tsx src/host/indexing/IndexingDialog.interaction.test.tsx src/host/indexing/MemoryIndexing.interaction.test.tsx
# After the review-scope correction: 47 passed, 5 files, 3.56 s.
npm run typecheck
# Passed after final source changes.
# From repository root:
.venv/bin/python -m unittest tests.architecture.shell.test_control_boundaries.ArchitectureBoundaryTests.test_spatial_module_is_lazy_presentation_only_and_authority_free tests.architecture.shell.test_control_boundaries.ArchitectureBoundaryTests.test_spatial_guard_still_rejects_headers_and_transport_in_extracted_media -q
# 2 passed, 0.229 s.
git diff --check
# Passed.
```

The skill's read-only structure checker passed separately for all eight affected
source directories: `host/indexing`, `host/workspace/composition`,
`contracts/relevance`, `modules/agentic/workspace`, `modules/agentic/semantic`,
`modules/spatial/presentation`, `modules/spatial/workspace`, and `host/app` under
`shell/web/src`. Invocation for each:
`python3 /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root <directory> --json`.

Disposable fixture, exact launch script, test logs and structure reports are in
`/private/tmp/branespace-conversation-recovery-20260924`. Launched with
`node /private/tmp/branespace-conversation-recovery-20260924/server.mjs` on
isolated loopback port 5281. Owned browser tab 15 closed, server stopped, and
`lsof -nP -iTCP:5281 -sTCP:LISTEN` confirmed no listener. The fixture uses
controlled owner responses and makes no Core/provider calls; it verifies UI
composition and recovery, not plugin compatibility or a fresh backend indexing
run. No user home, running service, plugin release or permission was changed.
No exhaustive suite, release build, or qualification gate was run.

### Approval badge with invisible decision controls — 2026-09-24

R&D, presentation-only correction. Read-only inspection of the reported live
conversation found three independent approval panels under one dock: native
computer operations, function tools, and response filters. The dock stylesheet
used `:has(> [hidden])` to hide itself. Any inactive sibling therefore hid the
entire dock, including another owner's pending review and its decision buttons.
This reproduced in a disposable browser fixture with the actual workspace,
three actual approval controllers, and production styles: a visible native
panel plus two hidden siblings produced `display: none` on the parent.

The dock now hides only when it has no visible direct child. Inactive owners
cannot hide a pending review belonging to another owner. No approval authority,
expiry, execution, polling, or retry contract changed. By live inspection the
original request had already expired before its computer operation started;
the operation did not run. No live decision or replacement request was sent.

| Scenario | Expected and actual result | Evidence / coverage |
| --- | --- | --- |
| Native review pending, two other owners inactive | Approval panel and both decision buttons remain visible above the composer | Disposable browser reproduction before/after the CSS fix; actual stylesheet regression |
| Native review hidden, function-tool panel visible | Shared dock remains visible | Computed-style regression using mounted workspace and production CSS |
| All approval owners hidden | Dock is hidden | Same regression |
| One explicit fixture Deny | Exactly one simulated decision, panel closes, focus returns to conversation | Browser fixture reported `Decisions: 1`; no Core, model, command, or printer call |
| Reconnection, uncertain decisions, late responses and response-filter reviews | Existing focused ownership and recovery tests pass | 47 tests across three files |

The visibility test uses the production stylesheet; its single outer CSS layer
is unwrapped because jsdom does not cascade layers. Browser evidence retains
the complete production styles. A separate deterministic selector comparison
records baseline `display: none` versus fixed `display: block` for the same
three-child arrangement. Two existing assertions were corrected to address
their intended elements: approval placement precedes the composer without
requiring adjacency, and response-filter technical details are queried inside
that panel rather than selecting the conversation activity disclosure.

Exact verification (from repository root unless noted):

```sh
npm --prefix shell/web run test:interaction -- src/modules/agentic/sessions/computerApproval.interaction.test.ts
# 20 passed, 4.04 s.
npm --prefix shell/web run test:interaction -- src/modules/agentic/sessions/responseConstruction.interaction.test.ts src/modules/agentic/functionTools/functionToolControls.test.ts
# 27 passed, 3.50 s, after correcting the overly broad details selector.
# From shell/web:
npm run typecheck
# Passed.
# From repository root:
python3 /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/modules/agentic/sessions
python3 /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/modules/agentic/workspace
# Both COMPLIANT; each directory has 15 source files.
git diff --check
# Passed.
```

Fixture source, safe selector evidence, and focused test logs are preserved at
`/private/tmp/branespace-approval-visibility-20260924`. Exact fixture launch:
`node /private/tmp/branespace-approval-visibility-20260924/server.mjs`, listening
only on loopback port 5282. Owned browser tab 16 was closed, the fixture server
stopped, and `lsof -nP -iTCP:5282 -sTCP:LISTEN` confirmed no listener. The user's
existing tab and running services were left open. This verifies presentation
and simulated decision handling, not a new live computer/printer operation or
plugin compatibility rehearsal. No paid model calls, home changes, release
builds, exhaustive suites, or qualification gates were run.

### Long computer approval content and inaccessible actions — 2026-09-24

R&D, Shell layout correction. A disposable browser fixture reproduced a
300-passage exact command in the real workspace and approval controller, with
the standard alert and an adjacent conversation recovery warning. The facts
declared `overflow-y: auto` but had no height constraint: at 1280×720 their
height and scroll height were both about 3498 px. The outer dock was scrollable,
but its 307 px viewport clipped an approval card several screen heights long;
its buttons were roughly 3900 px down the page. The previous visibility-only
regression did not exercise this long-content geometry.

The approval dock and native alert now propagate the available height through
flex layout. The review body scrolls while the decision row retains its space
outside that body. Full exact command text, authority identity, and keyboard
access remain intact. There is no command truncation or new decision behavior.
A short-window challenge also found that the recovery warning and composer
could shrink the dock to 36 px and its review body to zero. The active dock now
retains its bounded height; the surrounding layout can scroll when these
controls cannot fit together. This preserves access to the composer as well.

| Scenario | Expected and actual result | Evidence / coverage |
| --- | --- | --- |
| 300-passage command plus related-record warning, 1280×720 | Review body scrolls; both actions remain visible | Browser body 221 px with 3594 px of content; dock no longer overflows |
| Same long command, 390×640 | No horizontal clipping; keyboard can scroll details and Tab to Approve once | Browser screenshot and focus inspection; actions within viewport |
| Short window, 640×360 | Review body retains nonzero height; actions stay reachable; surrounding controls scroll | Browser body 59 px, dock 145 px; action bottom 185 px |
| Long review replaced by short review | Short content fits without internal overflow | Browser body client/scroll heights both 208 px |
| Explicit fixture Deny | One simulated decision, panel closes, focus returns to conversation | Browser `Decisions: 1`; no command execution |
| Hidden sibling panels, uncertain decisions and other approval owners | Existing behavior remains covered | 48 focused tests across three files |

The new regression mounts a long exact operation with production layout rules,
checks the shrinking/scrolling boundary and separate non-shrinking decision row,
preserves full text and keyboard access, and proves rendering submits no
decision. Real browser measurements provide geometry evidence that jsdom cannot.

Exact verification:

```sh
# Repository root:
npm --prefix shell/web run test:interaction -- src/modules/agentic/sessions/computerApproval.interaction.test.ts src/modules/agentic/sessions/responseConstruction.interaction.test.ts src/modules/agentic/functionTools/functionToolControls.test.ts
# 48 passed, 3 files, 4.05 s.
# From shell/web:
npm run typecheck
# Passed after correcting the new fixture's readonly/discriminated-union typing.
# Repository root:
python3 /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/modules/agentic/sessions
python3 /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/modules/agentic/workspace
# Both COMPLIANT, 15 source files each.
git diff --check
# Passed.
```

Safe fixture, pre-change CSS, and test logs are retained at
`/private/tmp/branespace-approval-scroll-20260924`. Fixture launch:
`node /private/tmp/branespace-approval-scroll-20260924/server.mjs`, isolated
loopback port 5283. Temporary viewport override reset, browser tab 17 closed,
server stopped, and `lsof -nP -iTCP:5283 -sTCP:LISTEN` found no listener.
No live approval, command, model call, printer action, home mutation, or service
restart was performed. Verification covers the presentation and simulated
decision path, not a fresh Core/plugin rehearsal or release qualification.

### Clear engine label and standard profile step popup — 2026-09-24

R&D, presentation only. The profile editor exposed the sequential engine's
technical provider-id suffix as `Sequential Trusted Host`. Its exact first-party
provider/plugin pair now displays `Branespace Agentic Engine — Full agentic
engine`, both among sibling providers and when it is the only option. Runtime
identity, saved selections, contracts, and permissions remain unchanged. The
alias is presentation text, not inferred capability support or routing.

The wizard step navigator already used Kobalte DropdownMenu, but its content had
only `br-menu`, omitting the shared `br-popup` recipe. A real browser fixture
confirmed a transparent background, zero border width, and no shadow. Adding
the standard class restores the common themed background, border, shadow and
glass treatment without a local CSS override or a replacement menu component.

| Scenario | Expected and actual result | Evidence / coverage |
| --- | --- | --- |
| Engine shown alone or among all three engine providers | Full agentic engine label; other labels remain distinct | Focused label tests; real ProfileSelect in browser |
| Another provider reuses a suffix or has a different owner | No first-party display alias inferred | Exact-identity regression |
| Step popup on Lunar with glass off | Opaque standard popup with border and shadow | Browser before/after: transparent → `rgb(45, 47, 54)`, 1 px border, shared shadow |
| Narrow 390×640 window, Pearl with glass on | Menu fits and uses readable shared glass material | Browser bounds inside viewport; shared 0.88-alpha material and 3 px blur |
| Choose Agent & model; dismiss with Escape | Step changes without saving; Escape returns focus to trigger | Browser navigation, `Simulated saves: 0`, collapsed trigger and zero remaining menus |

Exact verification:

```sh
# Repository root:
npm --prefix shell/web run test:interaction -- src/host/system/profiles/configuration/ProfileWizard.interaction.test.tsx src/host/system/profiles/catalog/SystemProfilePresentation.test.ts
# 7 passed, 2 files, 1.73 s.
# From shell/web:
npm run typecheck
# Passed.
# Repository root:
python3 /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/host/system/profiles/configuration
python3 /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/host/system/profiles/catalog
# Both COMPLIANT, 9 source files each.
git diff --check
# Passed.
```

Disposable fixture and logs: `/private/tmp/branespace-profile-presentation-20260924`.
Launch: `node /private/tmp/branespace-profile-presentation-20260924/server.mjs`.
Owned tab 18 closed, temporary viewport reset, server stopped, and
`lsof -nP -iTCP:5284 -sTCP:LISTEN` confirmed no listener. The fixture used actual
ProfileDialog, ProfileWizard, ProfileSelect and production styles with local
presentation state. No live profile save, Core call, service restart, provider
operation, release build, or qualification gate was performed.

### Connection workflow survives polling; useful plugin descriptions — 2026-09-24

R&D. The reported profile-repair polling exposed a Connections ownership bug:
`refreshRevision` shared the effect that invalidates authority and resets the
editor, details, confirmation and in-flight command. The two initial regression
scenarios reproduced an open dialog becoming `null` after a background refresh.
Replacing inventory objects could also remount keyed setup controls. The wider
Shell status-refresh scenario retained its workspace and settings identities;
that proposed global remount cause was not reproduced and its production code
was not changed.

Connections now defers background inventory replacement while a draft, detail,
confirmation or command is open. Opening a workflow aborts and fences any late
inventory read; closing it resumes inventory refresh. Saving into MCP setup is
one batched state change. Authority/operation-owner changes still invalidate the
workflow and remove secret inputs. Core's declaration and revision validation
remains authoritative at submission. No command is automatically repeated and
the underlying run-profile repair requirement is not suppressed or rebound.

The supplied ASGI trace showed a disconnected read during query validation.
`ClientDisconnect` from that stream is now translated to a bounded 400 response
with `no-store`, before owner dispatch. A subsequent ordinary inventory GET
works. This addresses the concrete exception; it does not treat a disconnect
after an effect as proof that the effect failed.

Plugin purpose was previously replaced by lifecycle fallback text for local
sources. Thirty source-owned descriptions now explain purpose, setup and limits,
including the distinct MCP Connections, MCP Gateway and Core Connection
Authorization roles and the unimplemented provider/channel placeholders. Core
reads bounded inert `catalog.json` prose; CRM/ERP use their existing
`registry/catalog.json` location. ADR-007 and the decision spine clarify its
non-authoritative role. Root metadata takes precedence, even if invalid.
Cards and About show prose separately from authoritative lifecycle facts. Text
is rendered literally, with no HTML interpretation or implementation-specific
description map in Core. Missing/invalid prose preserves lifecycle inspection.

The Registry development importer preserves this prose in listing metadata.
Description-only changes leave executable manifest and package bytes/digests
unchanged. No existing release was replaced, imported or activated for this
change; the running Registry's D1/R2 state was not refreshed.

| Scenario | Expected and actual result | Evidence / coverage |
| --- | --- | --- |
| Repeated refresh during connection draft and save | Same draft and save survive; one command | Two initial failing regressions pass after fix |
| Repeated refresh during MCP setup | Review remains mounted; no catalog discovery caused by polling; list refresh resumes on close | Interaction regression and disposable browser |
| Late list response removes selected record | Open details survives stale response | Deferred-read regression |
| Browser authority lost with a secret in a draft | Dialog closes; secret input removed | Regression; authority invalidation retained |
| Stream disconnect during remote-source GET validation | Safe client error, no owner call or new durable event; next GET succeeds | Real HTTP TestClient regression |
| Invalid, duplicate-key, oversized or redirected prose | Ignore prose without lifecycle effects or arbitrary file reads | Six metadata tests, including root/registry symlinks and FIFO |
| All current explicit source roots | Thirty plugins expose bounded descriptions without install, activation, runtime load or home creation | Actual source manifests through HTTP inventory |
| Prose changes across Registry preparation/import | Listing changes; runtime package identity does not | Disposable package comparison and SQLite import test |
| Repeated global operational refresh | Mounted workspace and settings identities retained | Focused SurfaceHost regression; no production change there |

Browser rehearsal used production Connections, ConnectionEditor,
RemoteToolSetup, PluginDetailsDialog and UI Kit styles with inert current MCP
declarations and in-memory operations on isolated port 5285. A two-second
refresh timer advanced beyond twenty revisions while the draft retained its
values. A delayed three-second save completed once and opened Sign-in and tools;
closing setup resumed inventory reads. The MCP About section displayed the new
setup guidance and separate lifecycle facts in the standard dialog. The fixture
had no compatible gateway, credentials, Core connection or external calls; this
is UI workflow evidence, not proof of live OAuth or MCP server compatibility.
The fixture emitted Solid owner-scope disposal warnings during polling; these
were not isolated in this slice, so no clean-console claim is made.

Exact verification from the Core repository, unless noted:

```sh
npm --prefix shell/web run test:interaction -- src/host/system/connections/SystemConnectionsPanel.interaction.test.tsx src/host/system/plugins/SystemPluginsPanel.interaction.test.tsx src/bridge/plugins/pluginSystemClient.test.ts
# 85 passed, 3 files, 2.13 s; existing jsdom scrollTo warnings only.
npm --prefix shell/web run test:interaction -- src/host/app/SurfaceHost.interaction.test.ts -t 'status refresh retains'
# 1 passed, 22 deliberately unselected, 1.69 s.
npm --prefix shell/web run typecheck
# Passed.
.venv/bin/python -m unittest tests.integration.extensions.catalogs.test_http_remote_sources
# 5 passed, 12.561 s.
.venv/bin/python -m unittest tests.integration.extensions.catalogs.test_plugin_catalog_metadata
# Final six cases passed, 0.096 s.
.venv/bin/python -B ../branespace_web/apps/registry/scripts/verify_development_catalog.py /Users/ivansivak/dev/projects/branespace
# 11 passed, 0.578 s; disposable outputs and SQLite only.
PYTHONPATH=. .venv/bin/python /private/tmp/branespace-connections-catalog-20260924/verify_actual_catalog.py
# Passed against all 30 actual source plugins; no home created.
.venv/bin/ruff check branespace/app/runtime/plugins/catalog_metadata.py branespace/app/services/extensions/management/lifecycle/dtos.py branespace/app/services/extensions/management/lifecycle/queries.py branespace/app/server/features/extensions/plugin_management/composition.py branespace/surfaces/http/features/extensions/plugin_management/contracts.py branespace/surfaces/http/features/extensions/plugin_management/catalog_schemas.py branespace/surfaces/http/features/governance/connections/remote_tool_routes.py tests/integration/extensions/catalogs/test_plugin_catalog_metadata.py tests/integration/extensions/catalogs/test_http_remote_sources.py tests/architecture/plugins/test_source_catalog_boundaries.py
# Passed.
git diff --check
# Passed.
```

Additional architecture check, with its limitation preserved:

```sh
.venv/bin/python -m unittest tests.integration.extensions.catalogs.test_plugin_catalog_metadata tests.integration.extensions.lifecycle.test_http_plugin_lifecycle tests.architecture.plugins.test_source_catalog_boundaries
# Initial 26 cases: metadata and HTTP lifecycle passed; six exact source-file
# inventories rejected the new inert catalog.json. Those expectations now admit
# exactly catalog.json plus plugin.json, preserving the no-runtime invariant.
.venv/bin/python -m unittest tests.integration.extensions.catalogs.test_plugin_catalog_metadata tests.architecture.plugins.test_source_catalog_boundaries
# 13/14 passed at that point. The remaining pre-existing assertion expects Core
# Conversations 0.2.3 while both HEAD and the unchanged manifest are 0.2.4.
# That unrelated version/contract expectation remains unresolved; this suite
# is not reported green. The two later metadata path cases pass separately above.
```

The structural checker was run with its default policy and `--json` on the
Connections directory, app runtime/plugins, lifecycle services, app and HTTP
plugin-management composition, HTTP connections, Shell bridge/contracts/plugins,
Shell host/system/plugins, host/app, styles/system, catalog integration tests,
architecture/plugins, and Core's plugins catalog. All changed code scopes pass.
The catalog scan reports three pre-existing unchanged manifests over 1000 lines:
core.agent_runtime (2076), core.models (2204), core.relevance (1554). No exception
or broad reorganization was introduced. CRM/ERP metadata uses existing Registry
directories to avoid increasing their already crowded root entry counts; the
external repositories' broader legacy layouts were not declared compliant.

Final challenge covered stale responses, lost authority, save-to-setup continuity,
literal prose, source containment and unchanged executable identity. Safe fixture
files and structural results remain under
`/private/tmp/branespace-connections-catalog-20260924`. Owned browser tab 19 and
Vite process 67751 were closed; port 5285 has no listener. The live home,
permissions, releases, providers and three user services were left untouched.
No paid calls, exhaustive suite, compatibility repin, production publication or
release qualification was performed. Fresh Core startup is needed to load the
backend fix; Registry listings acquire the prose on their next explicit import.

## 2026-09-25 — OAuth MCP setup after activation in a running development Core

R&D scope: the reported Cloudflare MCP connection save, the subsequent local
source command, and recovery after the required runtime becomes available.
This extends the preceding Connections slice; it does not qualify Cloudflare
OAuth exchange or remote tool execution.

Read-only live inspection established that the OAuth connection had been saved,
but there was no custom remote source. Core Connection Authorization was
installed, enabled and activated in canonical state, while the running Core's
plugin detail reported `runtimeLoaded=false`, `skipped_not_activated`, and
“plugin is not currently activated.” MCP Connections and MCP Gateway were
loaded. The running development process therefore held a snapshot from before
the OAuth steward's activation. The endpoint and authentication choice agree
with [Cloudflare's published instructions](https://github.com/cloudflare/mcp/blob/main/README.md).
No live setup command, OAuth preparation, approval, or remote discovery was run.

The local source owner checks the current OAuth profile before reserving an
idempotency command or writing a source. Its missing/stale runtime refusal was
being collapsed into generic HTTP 503. The Shell correctly treats ambiguous
503s as unknown outcomes, but this particular refusal had a known pre-mutation
outcome. This was an error classification and recovery-message defect; it was
not evidence of a rejected Cloudflare sign-in.

The correction preserves that distinction through a narrow application error,
HTTP projection and allowlisted `409 remote_source_oauth_runtime_unavailable`.
The Shell explains the unloaded/outdated OAuth support and development restart
prerequisite, retaining the saved connection and exact source request for an
explicit retry. Generic failures, lost responses and genuine unknown commits
retain their unknown-outcome behavior. No permission, identity, OAuth profile,
activation, runtime rollover, persistence or automatic-retry policy changed.
Accepted ADR-159/160 and their current applicable amendments remain governing;
this change adds no new architecture choice.

| Scenario | Expected and actual result | Evidence / regression |
| --- | --- | --- |
| OAuth plugin activated after runtime snapshot | Known refusal before source/idempotency mutation | Baseline failed with 503; new HTTP integration regression passes with 409 and no new event |
| Runtime reload followed by exact request | One active source for the existing connection | Same request/key returns 200; repeated request returns duplicate metadata, one source event total |
| Real current plugin combination | Same behavior through the HTTP surface | Disposable normal install/enable/activate with Core Connection Authorization, MCP Connections and MCP Gateway; stale snapshot then fresh mount |
| Specific refusal in Connections wizard | Actionable standard alert, saved connection retained | UI regression and browser fixture; Save disabled, Retry visible |
| Explicit retry in same dialog | Reuse exact request and connection; open Sign-in and tools | UI regression; browser counters: one connection save, two source attempts, exact retry true |
| Fresh page after partial setup | Edit existing connection and finish source setup | Interaction regression starts with saved connection and no source; no second createConnection call |
| True unknown commit/network or invalid response | Still unknown; no automatic retry or private diagnostics | Existing HTTP unknown-commit and bridge adversarial cases pass; even a 503 carrying the new code remains unknown |
| Local source setup | No sign-in, registration, DNS or discovery side effects | DNS-failing fixtures during HTTP create/recovery; UI asserts no sign-in preparation or discovery |

Exact verification, from the Core repository unless a working directory is
specified:

```sh
.venv/bin/python -m unittest tests.integration.extensions.authorization.registration.test_source_setup.OAuthSourceSetupTests.test_activation_without_runtime_reload_refuses_then_same_request_recovers
# Before fix: 1 failed, 12.156 s; expected 409, actual 503.
# After fix: 1 passed, 12.318 s.
.venv/bin/python -m unittest tests.integration.extensions.authorization.registration.test_source_setup.OAuthSourceSetupTests.test_web_can_create_oauth_source_without_registration_or_network_effects tests.integration.extensions.catalogs.test_http_remote_sources.RemoteSourceHttpTests.test_uncertain_source_commit_has_a_fixed_inspection_response
# 2 passed, 24.056 s.
PYTHONPATH=. .venv/bin/python /private/tmp/branespace-cloudflare-source-20260925/rehearse.py
# Actual plugins, local creation: passed; no network effects.
PYTHONPATH=. .venv/bin/python /private/tmp/branespace-cloudflare-source-20260925/recovery.py
# Actual plugins and HTTP: 409 -> fresh runtime -> same-key 200 -> duplicate 200.
# One source event; no external calls. Mounted resources closed in finally.
# Working directory: shell/web
npm run test:interaction -- src/bridge/connections/remoteToolClient.test.ts src/host/system/connections/SystemConnectionsPanel.interaction.test.tsx
# 33 passed, 2.04 s after supplying the missing OAuth-status test fixture.
npm run test:interaction -- src/host/system/connections/SystemConnectionsPanel.interaction.test.tsx
# Additional fresh-page recovery case: all 22 panel cases passed, 2.07 s.
npm run typecheck
# Passed after final test changes.
# Working directory: Core repository
.venv/bin/ruff check branespace/app/services/governance/connections/catalog/sources.py branespace/app/server/features/governance/connections/remote_tools.py branespace/surfaces/http/features/governance/connections/remote_tool_contracts.py branespace/surfaces/http/features/governance/connections/remote_tool_routes.py tests/integration/extensions/authorization/registration/test_source_setup.py
# Passed.
git diff --check
# Passed.
```

The default skill structure checker passed all seven affected code scopes:
app connections/catalog, app/server connections, HTTP connections,
authorization/registration integration tests, and Shell contracts/connections,
bridge/connections and host/system/connections. Results are preserved in
`/private/tmp/branespace-cloudflare-source-20260925/structure.json`. No structural
exceptions, dependencies or release artifacts were introduced.

The disposable browser rehearsal on port 5286 used the production Connections
components/styles and inert current MCP declarations with simulated source
responses. The backend rehearsal separately used actual plugins and actual
HTTP routes with test local authority. Together these establish local setup and
recovery, not a live Cloudflare login or end-to-end remote invocation. Browser
error logs were empty; the existing Solid owner-scope disposal warnings were
still emitted, so no clean-console claim is made.

Failure output, disposable homes, scripts and HTTP recovery evidence remain
under `/private/tmp/branespace-cloudflare-source-20260925`. The owned fixture
server and browser/inspection tabs were closed; the user's original tab was
left open. Live Core, Registry, Vite, home, releases, permissions and credentials
were not mutated or restarted. The current source-development Core must be
restarted by the operator to load the backend fix and activated OAuth runtime.
If the original setup dialog remains open, use Retry MCP setup. If it is closed,
edit the existing connection, choose OAuth, then save to finish local setup.
Cloudflare sign-in and discovery remain user-authorized follow-up steps.
No exhaustive suite, compatibility repin or release qualification was run.

## 2026-09-25 — Profile selection, Unicode relevance, expired MCP catalog, and query outcomes

R&D, not release qualification. The user's suggestion that repeated Next clicks
could have selected Ollama is consistent with a reproduced editor defect. It is
not proof of the exact historical sequence. Read-only inspection found the
saved profile named “Agent — gpt-6-sol” bound to Ollama's
`MedAIBase/Qwen3-VL-Embedding:2b`; its name is not execution authority.
No live profile, permission, plugin activation, Registry state or home was
changed. No paid model call was made; no user server was restarted.

### Current evidence and bounded scenarios

| Scenario | Expected | Observed baseline | Correction / focused evidence | Remaining boundary |
| --- | --- | --- | --- | --- |
| Edit saved OpenAI profile → catalog omits its model → Next / refresh | Keep exact submitted selection; require explicit replacement | Editor silently selected first Ollama option; regression expected the saved model but received `catalog-first` | Catalog refresh only initializes empty drafts. Edit discovery preserves absent models. Wizard blocks with recovery guidance until exact model is available or user explicitly chooses another. Real browser editor/controller rehearsal preserves OpenAI through Next → blocked → catalog recovery → Next, with zero saves | Historical click sequence cannot be proved; existing saved profile was not rewritten |
| Core returns 280-character summary containing non-BMP Unicode | Accept valid text, preserve upper bound | Python counted 280 code points; JavaScript counted 281 UTF-16 units and rejected a successful HTTP result | Bridge and spatial projection validators now count code points. Tests accept 279 ASCII + emoji and 280 emoji, reject 281 characters, and recover after valid projection returns | This slice does not audit every unrelated string limit |
| Conversation page reload with valid related-item responses | Current projections without failure panels | Fixing the bridge exposed a second identical check at spatial projection, producing “view could not be displayed” | Reproduced that second failure in the actual spatial module, fixed it, then reloaded the agent-owned diagnostic browser tab. Visible semantic and record projections were `current`, reader ready, no alerts | Old Operational status episodes are separate from the current view |
| Slow successful federation → canonical record/authority reads | Give the complete read enough time, without replaying federation | Observed 19.552-second successful federation, then follow-up reads aborted at the shared 20-second deadline | Record read budget is 45 seconds for federation plus presentation reads. Test accepts completion after 21 seconds, aborts a stalled later read at the bound, and proves no timer replay | Does not extend provider grants or provider deadlines; populated-corpus latency is not fully characterized |
| Empty promoted CRM/ERP target → conversation relevance query | No focus embedding is necessary when no target can match | Current empty target routes still read/embedded focus before returning zero claims | Local Vector returns the validated empty result after exact generation, database authority and vector-space checks. Real plugin worker/query regression proves no focus/feedback read or embedding; changed dimensions and revoked database access still fail | Optimization is plugin-owned and limited to conversation-reference queries |
| Query deadline → late plugin error → restart → new successful query | Durable query owner determines certainty; independent success cannot clear prior uncertainty | Two historical CRM/ERP operations were `outcome_unknown` / `relevance.invocation.deadline_exceeded`, while late generic observations said `operation_failed` / failed | Generic membrane defers `relevance.query` reporting to settlement owner. New unknown observations remain independent. Startup corrects old labels from exact operation evidence and adds canonical evidence without resolving or replaying. Tests cover late failure, independent success, pre-dispatch rejection, restart and idempotent status reads | No accepted query-specific abandonment/reconciliation command currently settles those old unknown operations; they remain active |
| Cloudflare OAuth → discovered catalog → five-minute expiry → profile tools | Distinguish sign-in, successful discovery, catalog freshness and profile binding | Both saved historical discovery operations accepted 3 tools and rejected 0. Current live catalog expired; current profile had no MCP tool bindings | Setup now says previous discovery succeeded, explains expiry, and directs explicit discovery and profile selection. Existing recovery/late-response tests retained; no automatic discovery or grant widening | Live Cloudflare discovery/invocation was not repeated; no claim of end-to-end live tool execution |
| `gpt-6-sol` inference with native image/web or MCP function roles | Provider advertises only supported exact capability/model contracts; no Core model coupling | OpenAI inference accepted the model, but older bounded native/function capability declarations omitted it. Current profile has no native image/web bindings | Provider-owned declarations and adapter regression cover native image generation, web search and all three function-call contracts for the officially documented model | Adapter tests use fixtures/loopback, not paid calls. Existing user-edited profile is not silently given tool roles; current profile editor preserves native bindings but has no control to add a missing native role |

OpenAI capability evidence: [official gpt-6-sol model page](https://developers.openai.com/api/docs/models/gpt-6-sol).
This native/function declaration follows Accepted ADR-148/159. It is distinct
from generic structured-text inference, whose consumer-supplied schema remains
model-agnostic. No model list was introduced into Memory or Core.

### Changes and verification

Main repository changes are in the profile controller/editor, the two Unicode
validation boundaries, the record-neighborhood deadline, MCP setup explanation,
query settlement reporting and Operational status presentation. The sibling
`provider.openai` and `relevance.local_vector` source patches were applied only
after reviewing their diffs and checking destination hashes. Their active
releases were not replaced. The Registry was not rebuilt or refreshed.

Focused Shell command, from `shell/web`: **8 files, 90 tests passed (5.03 s)**.
The Unicode spatial regression also checks that overlong content is still
rejected and a valid replacement restores the view. The deadline regression
checks both successful slow completion and bounded failure without replay.

```sh
npm run test:interaction -- src/host/system/composition/SystemProfileSelection.interaction.test.tsx src/host/system/composition/SystemProfileConfiguration.interaction.test.tsx src/host/system/composition/SystemProfileMutations.interaction.test.tsx src/bridge/relevance/spatialSemanticNeighborhoodClient.test.ts src/modules/spatial/records/neighborhood.test.ts src/modules/spatial/workspace/module.interaction.test.ts src/modules/spatial/workspace/spatialNavigation.interaction.test.ts src/host/system/connections/RemoteToolSetup.interaction.test.tsx
npm run typecheck
```

TypeScript typecheck passed. The spatial navigation tests initially exposed
five stale assertions from the earlier unified-alert placement change. They now
look for notices beside the composer, identify the five actual 3D controls,
and require no retry control when healthy; all 20 navigation tests pass.

Backend commands, from Core root:

```sh
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_query_settlement tests.integration.substrate.operational_failures.test_status tests.unit.app.services.relevance.test_invocations -q
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_query_settlement -q
```

The first run passed **30 tests (35.993 s)** before adding legacy startup
reconciliation. The final settlement module passes **3 tests (35.745 s)**,
including the added historical case. Its initial failure exposed that the
operational observation receipt is keyed by evidence, not diagnosis: correction
must add the exact terminal query record as new evidence, while retaining the
original observation in history. No receipt semantics were weakened.

Final applied OpenAI sources, from `provider.openai`: **37 tests passed (1.518 s)**.
The loopback transport test required sandbox network permission; restricted
attempts failed at localhost bind, before any provider call. The final run used
only disposable loopback peers and synthetic transport responses.

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace:/Users/ivansivak/dev/projects/branespace_plugins/provider.openai:/Users/ivansivak/dev/projects/branespace_plugins/provider.openai/tests /Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest test_native_tools_adapter test_function_tools test_model_capabilities -q
```

Final applied Local Vector sources, from Core root: **2 tests passed (0.080 s)**.

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace:/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector:/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector/tests .venv/bin/python -m unittest test_conversation_query -q
```

Ruff check/format were scoped to the changed Python files. `git diff --check`
passed. New capability tests were separated into `test_model_capabilities.py`
to keep the native-tool test below 1,000 lines and the tests directory at 15
entries. The skill structure checker passed the affected Core operational,
query, profile and spatial directories. Existing sibling-repository structural
debt remains: `openai_provider.py` is 1,372 lines (1,371 before this slice),
Local Vector's untouched `store.py` and `test_projection_lifecycle.py` exceed
1,000 lines, and plugin root/IDE mixed-layout violations remain. These are not
silently exempted or represented as structural qualification.

Disposable integrated rehearsal uses normal real plugin installation,
enablement, activation, settings, permission and HTTP operations, with a
synthetic embedding provider. It covers indexing/promotion, concurrent output,
pre-dispatch failure and receipt recovery, restart, revoke/regrant/rebuild,
upgrade/settings review, exact permission changes, preserved historical vector
spaces, overlapping queries and record-plugin disablement. No live model or
external service is used.

```sh
.venv/bin/python -u -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins --work-dir /private/tmp/branespace-profile-query-rehearsal-20260925-final
```

The initial rehearsal stopped at an outdated regression seed: an append-only
source advance returned `applied`, while the old fixture expected `retry`.
Current bounded-batch semantics permit that source advance. The failure fixture
now explicitly raises before provider entry, preserving its intended
non-dispatch/receipt-recovery test. The corrected rehearsal passed with 15
synthetic embedding calls and one final ready conversation index. The final
post-reconciliation result is recorded below.

Browser fixture source is retained under
`/private/tmp/branespace-profile-browser-20260925`; it uses the actual profile
controller/editor and deterministic catalogs on isolated port 5287. Its dependency
link was fixed before the successful browser rehearsal. No fixture save was
submitted. Browser verification of the user's conversation used only the
agent-owned diagnostic tab; no live configuration was edited.

Remaining product decisions: a safe owner-defined way to retire an old uncertain
query availability incident without claiming that its historical model effect
was settled, and a GUI path for explicitly adding missing native image/web
roles to a customized profile. Neither is implemented here by hiding warnings,
rewriting profile choices, granting permissions or retrying unknown effects.

Final post-reconciliation rehearsal: **passed, exit 0**, all 12 reported
milestones, `{"embedding_calls": 15, "indexes": 1}`. Safe output retained at
`/private/tmp/branespace-profile-query-rehearsal-20260925-final.log`. Final Ruff,
TypeScript typecheck and whitespace checks passed. The agent-owned fixture
server and diagnostic tabs were stopped/closed. User-owned tabs and servers
were left running. Exhaustive suites, release artifacts, compatibility locks,
Registry publication and live provider calls were not run.

## 2026-09-25 — Fresh setup, profile, connection and runtime workflow audit

R&D baseline: `c09a6c8a` (`fixes`), initially clean Core worktree. The goal is
completion through supported user interfaces on a disposable home, including
runtime transitions after startup. The old development home is deliberately
excluded from repairs. No claim of exhaustive combinations or release
qualification is made. Provider network behavior uses deterministic loopback
fixtures; actual supported plugins go through normal lifecycle operations.

Initial risk priorities and bounded scenarios (results updated below):

| ID | Sequence and expected behavior | Baseline evidence / status |
| --- | --- | --- |
| FRESH-01 | Blank home → provider discovery → defaults → exact permissions → two Agent turns. Finish setup without a hidden restart or missing authorization. | Existing onboarding tests: 66 passed, one obsolete test expected configured repair to open setup automatically. Corrected fixture to explicitly reopen setup; no product auto-open regression. Browser rehearsal started on isolated Core8877/Shell5273 with real plugins and synthetic Ollama. |
| FRESH-02 | Saved default → edit → Next → missing/late account catalog → explicit replacement only. Never change provider/model incidentally. | Confirmed differing catalog paths: onboarding uses provider account catalog; sequential editor only used recommended compatibility options. Existing exact-model resolution was omitted by HTTP adapter. |
| FRESH-03 | Source release changes → reopen setup → review exact plugin → lifecycle update → Core generation replacement → return to setup. | Confirmed setup could change lifecycle then demand manual restart; direct Web development launch lacked installed supervisor rollover. Repair must precede configuration writes and preserve exact identity. |
| FRESH-04 | Agent running → onboarding or plugin mutation → definite refusal → finish Agent → explicit mutation succeeds. | Plugin Manager has activity admission; onboarding bypassed that gate. Backend owner is correcting shared admission. |
| FRESH-05 | Check Registry → newer/older/missing advertised entry → plugin card/details → valid local replacement or honest unavailable acquisition. | Card badges absent; opaque disabled activation hid already projected blockers. Same-version moved source could not be replaced from Shell. |
| FRESH-06 | Reviewed Registry snapshot A → newer B → replay A; prose-only changes; additive catalog imports. | Real disposable SQLite reproduction found old snapshot replay could regress advertised version; snapshot identity omitted listing prose. No automatic source mirroring or live publication. |
| FRESH-07 | OAuth setup loses response → bounded unconfirmed display → read same operation; discovery succeeds with zero tools or expires. | Confirmed missing UI deadlines could leave permanent busy state; success presentation did not distinguish zero admitted tools. No automatic effect retry. |
| FRESH-08 | Reopen setup after settings changes → delayed prior inspection → repair dialog → check readiness. | Added stale inspection fence and fresh explicit-open read; preserves current defaults and keeps setup/conversation mounted during exact-plugin repair. |
| FRESH-09 | Explicit image/web role selection → save customized profile → fresh authorization → provider-owned execution. | Backend already supports exact optional roles, but editors had no controls to add missing roles. Extend existing contracts without implicit authority expansion. |

Focused parent verification after the first repair/navigation slice:
`npm run test:interaction -- src/host/onboarding/OnboardingWizard.interaction.test.tsx src/host/onboarding/OnboardingInference.interaction.test.tsx src/host/onboarding/OnboardingProviders.interaction.test.tsx src/host/onboarding/OnboardingWizard.secrets.interaction.test.tsx src/bridge/onboarding/onboardingClient.test.ts`
from `shell/web`: **83 passed (5 files, 3.78 seconds)**. This is slice evidence,
not the final integrated result. Final cross-boundary checks and cleanup follow.

Additional reproduced boundary defect (FRESH-10): profile/model/Memory/connection
inspection sometimes joined a mounted immutable release against the latest
mutable source catalog. An unactivated source edit therefore removed valid
choices or availability. These reads now borrow checked mounted publication
evidence; canonical lifecycle changes still invalidate it. New-loading and
worker-launch artifact checks retain their existing semantics. Regression
evidence includes the actual function-tool composition HTTP route, static and
exact model choices, sequential Memory child authority, and connection defaults.

Focused verification completed during this audit:

- `npm run test:interaction -- src/host/app/SurfaceHost.interaction.test.ts src/host/onboarding/OnboardingWizard.interaction.test.tsx src/bridge/onboarding/onboardingClient.test.ts`
  from `shell/web`: **62 passed**, including nested repair focus return and
  superseded onboarding inspection/spinner ownership.
- `npm run test:interaction -- src/host/system/connections/OAuthConnectionSetup.interaction.test.tsx src/host/system/connections/RemoteToolSetup.interaction.test.tsx src/bridge/connections/remoteToolClient.test.ts src/host/system/connections/SystemConnectionsPanel.interaction.test.tsx src/host/permissions/SystemRelevancePermissionsPanel.interaction.test.tsx src/host/permissions/FunctionToolGrantPanel.interaction.test.tsx`:
  **109 passed**. After adding explicit Open profiles navigation, its two affected
  connection panel/setup test files passed **37 tests**.
- `.venv/bin/python -m unittest tests.integration.extensions.catalogs.test_http_catalog_setup -q`:
  **4 passed** (56.364 seconds).
- `.venv/bin/python -m unittest tests.integration.connections.test_source_observation tests.integration.connections.test_http_connections.HttpConnectionRouteTests.test_get_connections_smoke_lists_record_and_resolved_default -q`:
  **10 passed** (126.008 seconds); mounted-default regression failed before its fix.
- `.venv/bin/python -m unittest tests.integration.agents.function_tools.profiles.test_composition_choice_continuity -q`:
  **2 passed** (25.119 seconds). Source edit preserves exact choices without journal
  changes; disable before/during metadata inspection returns unavailable.
- `.venv/bin/python -m unittest tests.integration.models.provider_options.test_published_model_provider_options tests.integration.agents.runs.composition.test_sequential_options -q`:
  **10 passed** (116.522 seconds).
- `.venv/bin/python -m unittest tests.integration.onboarding.test_http_onboarding tests.unit.app.services.onboarding.test_commands tests.integration.extensions.lifecycle.test_http_plugin_lifecycle -q`:
  **31 passed** (90.755 seconds).
- `.venv/bin/python -m unittest tests.unit.app.development.test_development_supervisor_process -q`:
  **1 passed** (21.824 seconds), real CLI/HTTP install → enable → activate → disable,
  three replacements with stable listener/lifetime/browser binding, then clean stop.
- `.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins --work-dir /private/tmp/branespace-reliability-integrated-20260925`:
  **passed, exit 0**, all twelve milestones; `embedding_calls=15`, `indexes=1`.
  Includes concurrent turns/indexing, finalization source advance, deterministic
  receipt failure, restart, partial rebuild/revocation, explicit recovery, release
  and 4D→8D changes, query contention, and record-plugin disable/recovery. Injected
  uncertain-receipt warnings are expected evidence and remain authoritative.

Actual browser slices used production components and isolated fixtures: saved
model/Next/custom provider model and image-role selection (5287); plugin badges,
moved-source replacement and detail actions (5288); OAuth lost-read recovery,
empty→three-tool discovery and permission refresh failure/recovery (5289).
Those slice servers and tabs were closed. These are deterministic compatibility
checks, not live Cloudflare OAuth or paid image-generation validation.

Registry checks in the sibling Web monorepo: the development catalog verifier
passed **16 tests**, the source Worker metadata verifier and Worker TypeScript
check passed. The real Ollama 0.1.17 reviewed snapshot was imported into disposable
D1/R2 only. Core's actual Registry client verified discovery, manifest/artifact
digests and stable whole-catalog revision via port 5291 using
`apps/registry/scripts/verify_development_http.py --core-root /Users/ivansivak/dev/projects/branespace --bundle /private/tmp/branespace-registry-audit-20260925/real-ollama-review --origin http://127.0.0.1:5291`.
Remote acquisition remains explicitly unavailable under the current decision;
advertised metadata never authorizes executable installation.

Combined browser rehearsal, first pass (real Registry 5291, normal supervised
Core 8877, Shell 5273, deterministic Ollama HTTP fixture 8878): blank home →
Registry identity confirmation → real Ollama preparation → inference/embedding
selection → defaults → separate profile/query/model/indexing grants → Finish
setup passed. Two Agent turns completed, and the second inference received the
first turn's retained Memory marker. No indexing incident was logged. Browser
reload retained both replies and the authorized exact profile.

The combined pass also exposed three additional defects that isolated slices
missed; they are regression seeds and must be resolved before closeout:

- FRESH-11: a second tab opened during an ordinary Agent turn displayed
  “Computer-operation approval unavailable” and an approval badge despite no
  pending computer operation. It cleared at turn completion. The read path
  checked presenter affinity before checking absence. Recovery must distinguish
  absence for another valid same-authority tab from access to an actual pending
  packet; exact decision ownership remains unchanged.
- FRESH-12: onboarding's exact-plugin repair opened the plugin dialog before
  its parent Settings dialog. The child existed in the DOM but was hidden behind
  the modal parent; Settings also retained the old source inventory on reopening.
  Real accessibility state, not just dialog text existence, exposed this defect.
- FRESH-13: after successful monotonic onboarding expansion, the source-only
  Core Conversations plugin incorrectly offered Reload activated release. Its
  exact inert declaration was present in publication metadata, but omitted from
  the runtime-bearing digest list used by the new flag.

Focused architecture command:
`.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries tests.architecture.plugins.test_source_catalog_boundaries tests.architecture.plugins.test_runtime_activation_boundaries tests.architecture.memory.test_memory_runtime_boundaries tests.architecture.connections.test_connection_lifecycle_boundaries tests.architecture.models.inference.test_bound_model_inference_architecture -q`
ran **101 tests: 99 passed, 2 failed**. One new failure correctly rejected a
runtime-aware helper inside the inert connection lifecycle module; that helper
was moved to the runtime-aware composition boundary without relaxing the
guard. The other was a pre-existing stale Core Conversations 0.2.3/text-only
fixture: `HEAD` already contains 0.2.4 and four image facets. Its exact expected
manifest was aligned with that baseline, and the individual guard then passed.

The connection architecture guard and mounted-default HTTP regression then
passed together (**2 tests, 14.813 seconds**). The runtime-aware code belongs in
server composition; the inert lifecycle query module has no remaining change.

Combined-pass corrections and retests:

- FRESH-11: the presenter now permits another explicitly identified, live tab
  under the same authority to read only proven absence of a pending approval.
  Pending packets, decisions and uncertain inspections retain their original
  presenter rules. Accepted ADR-123 and its exact companion record this narrow
  distinction. The real HTTP sequence none → pending → wrong-tab refusal →
  owner denial → none and its ADR guard passed (**2 tests, 12.775 seconds**).
- FRESH-12: Settings opens/registers before its requested nested dialog and
  refreshes its plugin inventory on reopening. Actual browser retest passed:
  onboarding → Review Agentic engine → focused/topmost plugin details, showing
  installed 0.3.25 and staged source 0.3.26 → close details → close Settings →
  focus returns to Review in the preserved onboarding wizard. No manual Refresh
  was needed. Failed inventory reads retain details but disable stale actions.
- FRESH-13: exact inert declarations captured during first-run expansion count
  as current without requiring a runtime entrypoint. Regression first failed
  with a false reload flag; the inert-release and different-artifact cases then
  passed (**2 tests, 28.654 seconds**).
- FRESH-14: staged source-only engine version change left the exact saved
  profile Ready, but a third actual Agent turn failed before Run admission.
  Read-only `SQLiteAgentSessionTurnStore` inspection found `unavailable`, with
  no invocation/job/run identity; the first two turns completed. Execution
  currentness and bound model callback paths still read mutable source catalogs
  rather than the checked mounted publication. This is a separate execution
  join from the FRESH-10 inspection fix; final regression/rehearsal follows.

Exact focused commands for these fixes:

```sh
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.http.test_route_responses.SequentialHttpRouteResponseTests.test_second_live_tab_reads_absence_but_cannot_read_another_tabs_pending_packet tests.architecture.conversations.test_accepted_durable_agent_session_adr.AcceptedDurableAgentSessionAdrTests.test_other_presenter_can_only_read_proven_approval_absence -q
.venv/bin/python -m unittest tests.integration.onboarding.test_upgrade_recovery.OnboardingUpgradeRecoveryTests.test_inert_onboarding_release_is_current_until_explicit_replacement tests.integration.onboarding.test_upgrade_recovery.OnboardingUpgradeRecoveryTests.test_inventory_detects_same_manifest_with_different_activated_artifact -q
```

Additional final model/editor checks: seven Shell files passed **85 tests**;
native-tool/onboarding bridge files passed **28 tests**. Sequential HTTP options
passed **11**, endpoint composition **9**, native-tool options **3**, and the
final Memory/model rejection subset **8**. These verify exact custom/saved
choices, explicit provider preservation, native role identity including plugin
owner, and retained rejection after a source edit; no model-name list was added
to Core or Shell.

```sh
npm --prefix shell/web run test:interaction -- src/host/system/composition/SystemProfileSelection.interaction.test.tsx src/host/system/composition/SystemProfileConfiguration.interaction.test.tsx src/host/system/composition/SystemProfileMutations.interaction.test.tsx src/host/system/profiles/functionTools/FunctionToolProfileEditor.interaction.test.tsx src/host/system/profiles/configuration/ProfileControls.interaction.test.tsx src/host/system/profiles/configuration/NativeToolFields.interaction.test.tsx src/bridge/onboarding/onboardingClient.test.ts
npm --prefix shell/web run test:interaction -- src/bridge/onboarding/nativeToolOptions.test.ts src/bridge/onboarding/onboardingClient.test.ts
.venv/bin/python -m unittest tests.integration.agents.runs.composition.test_sequential_http_options -q
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.http.test_endpoint_composition -q
.venv/bin/python -m unittest tests.integration.onboarding.test_native_tool_options -q
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.memory.test_child_authority.SequentialMemoryChildAuthorityTests.test_retention_model_rejection_survives_unactivated_source_edit tests.integration.agents.runs.sequential.memory.test_child_authority.SequentialMemoryChildAuthorityTests.test_clean_home_derives_exact_settings_children_without_granting_them tests.integration.extensions.settings.test_plugin_settings_commands.ModelProviderOptionInspectionTests tests.integration.models.provider_options.test_model_provider_options_facet.ModelProviderOptionsQueryTests.test_exact_inspection_treats_a_substituted_model_as_trusted_rejection -q
```

Supervisor/browser-authority slice: **60 tests passed (14.865 seconds)**;
runtime-activation/ADR slice **23 passed (4.790 seconds)**. Two additional
coordinator startup-stop cases brought the final coordinator/ADR subset to
**9 passed**. The real process test above remains the integration evidence.

```sh
.venv/bin/python -m unittest tests.unit.app.development.test_development_supervisor tests.unit.app.runtime.test_web_shell_supervisor tests.unit.app.runtime.test_web_shell_supervisor_restart_safety tests.integration.governance.authority.test_development_shell_recovery tests.integration.governance.authority.test_http_shell_authority_handoff tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests -q
.venv/bin/python -m unittest tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests tests.architecture.plugins.test_runtime_activation_boundaries -q
.venv/bin/python -m unittest tests.unit.app.development.test_development_supervisor tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests -q
```

FRESH-14 correction: initial Agent currentness now checks the captured mounted
generation against canonical lifecycle state. The presealed model child retains
the same checked publication for subsequent callbacks. Its exact caller/provider
selection is validated, and incomplete or substituted publication custody is
rejected. Source edits do not silently load a new release; staged executable
tampering, canonical disablement and revoked grants still stop execution.
The following commands passed **19 + 3 + 1 + 1 tests**, respectively
(245.262, 78.821, 14.858 and 14.563 seconds):

```sh
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.execution.test_prelaunch_currentness tests.integration.agents.runs.sequential.execution.test_currentness -q
.venv/bin/python -m unittest tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_published_child_loads_once_but_rechecks_revocation_and_changeback tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_legacy_child_keeps_full_runtime_observations tests.integration.agents.runs.sequential.execution.test_model_callback.SequentialAgentModelCallbackTests.test_currentness_and_grant_drift_fail_before_the_bound_leaf_effect -q
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.admission.test_consumption_authority_fence.SequentialAgentConsumptionAuthorityFenceTests.test_model_grant_revoked_before_begin_invalidates_zero_lifecycle -q
.venv/bin/python -m unittest tests.integration.agents.runs.sequential.admission.test_published_execution -q
```

Final independent review found FRESH-15: lost-response activation recovery could
self-verify an observed mounted artifact when the owner's canonical comparison
was unknown. Recovery now requires explicit owner confirmation that canonical
activation and mounted release correspond. Null or omitted comparison evidence
retains the authority hold. This also means older Core inventory responses that
omit the field cannot certify managed activation recovery. Normal inactive
enablement remains verifiable. Exact helper and bootstrap-path tests passed
**28 + 37 tests**; typecheck and the amended ADR structural assertion passed.

```sh
npm --prefix shell/web run test:interaction -- src/host/system/plugins/pluginRuntimeReconciliation.test.ts
npm --prefix shell/web run test:interaction -- src/bootstrap/trustedShellRecovery.test.ts src/bootstrap/trustedShellBootstrap.test.ts
.venv/bin/python -m unittest tests.architecture.repository.test_project_metadata.AcceptedControlledRuntimeRolloverAdrTests.test_adr_164_is_accepted_bounded_and_reciprocal -q
```

Combined browser update sequence passed: exact Engine replacement 0.3.25 →
0.3.26, enable, confirm activation, three controlled Core replacements on the
same listener, browser authority recovery, explicitly reopened onboarding,
unchanged inference/embedding selections, review the changed exact context
permission, Finish setup, conversation Ready. No manual Core restart was needed
for this update. A concurrent development HMR source edit reloaded the page
after activation, so setup was explicitly reopened rather than claiming that
an open wizard survived that source-code reload.

A subsequent deliberately separate cold restart failed before child readiness
and was retained as FRESH-16. Evidence is in the disposable
`core.log`; the successful generation chain was also copied to
`core-first-generation-chain.log`. No startup result was represented as success.

FRESH-16 diagnosis reproduced macOS `TIME_WAIT`: closed accepted connections
prevented the development launch from immediately reserving its fixed port
with `SO_REUSEADDR=0`. Development now uses address reuse without `SO_REUSEPORT`;
installed listener defaults are unchanged. An occupied live listener still
refuses startup, and a bind failure now reports a bounded useful diagnostic.
The final process regression and cleanup are recorded below.

Final combined browser retest passed on the corrected sources. A complete
Core stop/start recovered the existing bookmarked conversation without consuming
the new one-time launch link. With canonical engine 0.3.26 still active, a source
manifest was temporarily changed to 0.3.27 and the exact previously failing
prompt was submitted again. It completed in **26 seconds**, with one real Agent
fixture inference, one Memory retention inference, three embedding calls and
confirmed recalled Memory. The second tab was observed during execution with
normal progress and no false approval warning, then returned to Ready.
Operational status was **Normal**. No indexing receipt incident or Core
exception was logged during this successful run. The temporary source manifest
was restored to 0.3.26 afterward; no lifecycle event was hidden or rewritten.

The final architecture check initially caught the two new private model custody
fields missing from its exact structural fixture. The fixture now includes
their exact types and asserts nonserialized/noncomparison defaults; the existing
behavior test rejects half-missing and wrong-caller proof. Its **7 architecture
tests pass**. Final Ruff check/format passed all **61 changed Python files**;
TypeScript typecheck and whitespace checks passed. The skill structure checker
passed the final **62 affected source-directory scopes** without exceptions.

Remaining bounded performance gap: the first two-tab rehearsal made 3,879
Ollama `/api/show` metadata requests over approximately 25 minutes versus four
generation requests. Exact provider inspection intentionally verifies `/tags`
before and after `/show`; no provider metadata cache exists or was bypassed.
Inference, Memory inference and Memory embeddings each request inspection during
availability checks. HTTP access logs were not enabled, so the exact share due
to profile polling versus indexing inspection is unmeasured. No speculative
cache or authority shortcut was introduced. This does not block the verified
lifecycle/recovery flow but merits a separate measured performance slice.

Unsupported/unrun boundaries remain explicit: no live Cloudflare OAuth/tool
call, paid cloud inference or image generation was performed; those adapter/UI
paths used deterministic fixtures. Remote plugin acquisition remains outside
the current accepted milestone. No exhaustive suite, release qualification,
compatibility repin, production Registry publication or release-artifact build
was run. The old user home and user-owned servers were not changed.

FRESH-16 final verification passed:

```sh
.venv/bin/python -m unittest tests.unit.app.development.test_development_supervisor_process -q
.venv/bin/python -m unittest tests.unit.app.development.test_development_supervisor tests.unit.app.runtime.test_web_shell_supervisor tests.unit.app.runtime.test_web_shell_supervisor_restart_safety -q
```

The process module passed **2 tests (25.335 seconds)**: actual CLI lifecycle,
open HTTP keep-alive → SIGTERM → proven `TIME_WAIT` refusal with the old bind
policy → immediate same-home/same-port restart → existing browser binding
renewal under a new supervisor lifetime; and refusal of an occupied live
listener. The coordinator/shared-supervisor subset passed **33 tests**.

The complete browser harness was launched with
`.venv/bin/python -u /private/tmp/branespace-fresh-workflow-20260925/driver.py --registry-url http://127.0.0.1:5291`,
then with `--resume` for the full restart. It staged supported plugin sources,
used a disposable home and an HTTP Ollama fixture, and launched the normal
`branespace serve --shell-url` interface. The final source-change turn passed
after restart; the initial failure remains visible in history as evidence.

Cleanup confirmed: both rehearsal tabs closed; driver/Core/model exited **0**;
Vite and Registry stopped intentionally with SIGINT. `lsof -nP -iTCP:5273
-iTCP:5291 -iTCP:8877 -iTCP:8878 -iTCP:9230 -sTCP:LISTEN` returned no listeners.
The recorded final `launch_consumed=false` confirms bookmark renewal used the
existing browser binding, not a new trusted launch. Disposable evidence remains
under `/private/tmp/branespace-fresh-workflow-20260925`,
`/private/tmp/branespace-reliability-integrated-20260925` and
`/private/tmp/branespace-registry-audit-20260925`.


### User-requested fresh development reset — 2026-09-25, 11:38 UTC

Operational reset only. The user stopped all three servers and requested a
fresh environment. Guarded checks confirmed no listeners on 8774, 5173 or 5179
and no open files under the reset targets. Three existing paths (development
home, local Registry state and Shell Vite cache) were moved into the private
archive `/Users/ivansivak/Branespace-reset-archives/20260925T113814.317619Z`.
Source trees, earlier archives and browser storage were preserved.

The normal initializer applied 67 migrations to the new 0700
`/Users/ivansivak/.branespace-dev`. Doctor reports healthy, 30 valid source
manifests, zero installed/enabled/activated/loaded plugins and zero active
grants. Onboarding is `needs_setup`, without provider connections or model
defaults. The local Registry was initialized with four migrations and seven
current, verified, non-publishable development snapshots. Catalog/source check
reports `matches: true`, no differences. All three servers remain stopped.

Commands (all successful; final lsof returned 1 with no listeners):

```sh
.venv/bin/python -B /Users/ivansivak/dev/projects/branespace_web/apps/registry/scripts/development_catalog.py --core-root /Users/ivansivak/dev/projects/branespace --sources /private/tmp/branespace-reset-20260925T113739.457707Z/sources.json --output /private/tmp/branespace-reset-20260925T113739.457707Z/catalog
.venv/bin/python -B /Users/ivansivak/dev/projects/branespace_web/apps/registry/scripts/development_catalog.py --verify /private/tmp/branespace-reset-20260925T113739.457707Z/catalog
.venv/bin/python -B /private/tmp/branespace-reset-20260925T113739.457707Z/reset.py
# From ../branespace_web:
WRANGLER_SEND_METRICS=false CI=1 WRANGLER_LOG_PATH=/private/tmp/branespace-reset-20260925T113739.457707Z/registry-import.log npm run registry:catalog:import:local -- --core-root /Users/ivansivak/dev/projects/branespace --bundle /private/tmp/branespace-reset-20260925T113739.457707Z/catalog --persist-to /Users/ivansivak/dev/projects/branespace_web/.wrangler/state/registry
# From Core:
.venv/bin/python -B -m branespace doctor --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
.venv/bin/python -B -m branespace onboarding status --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
.venv/bin/python -B /Users/ivansivak/dev/projects/branespace_web/apps/registry/scripts/development_catalog.py --core-root /Users/ivansivak/dev/projects/branespace --sources /private/tmp/branespace-reset-20260925T113739.457707Z/sources.json --check /private/tmp/branespace-reset-20260925T113739.457707Z/catalog
lsof -nP -iTCP:8774 -iTCP:5173 -iTCP:5179 -sTCP:LISTEN
```

Safe reset metadata is `/private/tmp/branespace-reset-20260925T113739.457707Z/result.json`.
No model calls, product suites, production publication or release qualification
were performed. Use the new trusted launch URL from Core in a fresh tab when
retesting; the old home's browser authority is not carried into the new home.


### Concurrent sessions and authorization responsiveness — 2026-09-25

R&D slice prompted by a new session's authorization timing out while another
session was running. This is a bounded concurrency investigation, not release
qualification or an unlimited-session throughput claim. The existing dirty
worktree and user-owned services/home remain separate from this rehearsal.

| Scenario | Expected result | Baseline / evidence | Verification status |
| --- | --- | --- | --- |
| CONC-01: held inference → open another session → inspect profile | Read completes independently of the first inference | Actual staged Ollama/Agent/Memory plugins, normal supervised Core, disposable home, Vite and browser: second session reaches `Run profiles unavailable` / request timed out while first response remains held; read recovers after release. `/private/tmp/branespace-concurrency-20260925/baseline-evidence.json` and model-arrivals timeline preserve failure. | Fixed; four real-plugin model calls overlapped and all four turns completed |
| CONC-02: concurrent callbacks from exact snapshot, including overlapping local module names | Independent callbacks overlap without changing release provenance | Event-barrier baseline `/private/tmp/test_snapshot_overlap.py`: second callback cannot enter before first completes. | Fixed; focused concurrency, provenance, import and reflection regressions passed |
| CONC-03: navigate through eight working session views with a six-connection transport budget | Background projections do not starve authorization/control reads | Shell regression reproduces starvation from retained inactive SSE streams. | Focused stream/visibility correction passed; native visibility limitation recorded below |
| CONC-04: two browser pages, hide/reveal/reconnect while turns continue | Hidden transcript releases stream; selected visible transcript resumes cursor and exact approval attention | Visibility was not tied to stream lifetime. | Focused stream/visibility correction passed; native visibility limitation recorded below |
| CONC-05: ordinary session worker with independent queued turns | Bounded overlap across sessions; same-session serialization, queued overflow, cancellation and shutdown remain exact | Worker awaited each entire turn before claiming another; ADR-134 explicitly documented the first implementation as single consumer. | Fixed; four running/two queued, shutdown, cancellation and unknown-outcome regressions passed |

Disposable baseline commands:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /private/tmp/branespace-concurrency-20260925/driver.py
BRANESPACE_API_TARGET=http://127.0.0.1:8877 npm --prefix shell/web run dev -- --port 5273 --strictPort
```

The driver stages actual supported sources, applies the normal stopped-node
onboarding command, starts the normal supervised `serve --shell-url` interface,
and directs model traffic exclusively to its loopback protocol fixture. Exact
profile grants are exercised in the disposable Web Shell. A fixture barrier
holds the first model response for 43.334 seconds; no live or paid model is
contacted. The first and second session IDs are retained in the private evidence.


The global runtime import lock enclosed complete retained plugin callbacks,
including network waits. Verified snapshot callbacks now resolve their own
private modules without replacing ordinary process-global plugin names.
Registration continues recording logical imported-module provenance, and
worker-import exclusions, pinned-byte checks and exact grants are retained.
The independent review caught and closed recursive-package, star/dynamic import,
reflection, failed-module cleanup and legacy-scope cleanup regressions before
final verification. Legacy callbacks and clean-exec bootstrap keep their
existing guarded import path. ADR-016/118 and the exact companion clarify the
implementation without changing permission or release identities.

The separate ordinary session worker now owns four bounded consumers instead
of a global single consumer. Excess accepted turns remain in the durable queue;
same-session nonterminal exclusion and per-resource admission are preserved.
ADR-134 and its current spine entry were amended before implementation.
Function-tool Web sessions retain their existing separate 16-owner bound.

In the disposable browser, four independent sessions reached the actual Ollama
adapter's inference endpoint before any response was released. All four later
published the expected answer and canonical `completed` turns; Memory retention
and recalled context also completed. Evidence: `four-active-evidence.json`,
`completed-evidence.json` and four CLI inspection outputs under
`/private/tmp/branespace-concurrency-20260925`. This includes actual staged
plugins, ordinary lifecycle/setup commands and the real Web Shell, not only
mocked registry callbacks. Related-source authorization was deliberately not
part of the CLI setup; the expected permission guidance remained visible.

Focused commands/results:

```sh
.venv/bin/python -m unittest tests.unit.app.runtime.test_plugin_runtime_concurrency tests.unit.app.runtime.test_plugin_runtime_snapshot_imports tests.integration.extensions.runtime_models.test_plugin_runtime_model_embedding_authorities.ModelEmbeddingRuntimeRegistrationTests.test_retained_options_resolver_executes_inside_runtime_import_scope tests.integration.extensions.runtime_memory.test_plugin_runtime_memory_active_generation_pins.MemoryActiveGenerationPinRuntimeRegistrationTests.test_retained_resolver_executes_inside_runtime_import_scope tests.integration.extensions.runtime_agents.test_plugin_runtime_sequential_agent_worker_facets -q
# 27 passed, 0.024s.
.venv/bin/python -m unittest tests.unit.app.runtime.test_plugin_runtime_concurrency tests.integration.agents.runs.sequential.admission.test_published_execution -q
# 11 passed at that checkpoint, 14.226s; later-added loader tests are in the 27-test final selection above.
.venv/bin/python -m unittest tests.integration.agents.session_execution.test_concurrent_worker.ConcurrentSessionWorkerTests.test_consumer_failure_fences_claims_without_cancelling_sibling_effects tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_concurrent_queue_prechecks_still_claim_a_turn_only_once tests.integration.agents.sessions.test_http_session_activity.HttpDurableAgentSessionTests.test_browser_projection_can_disconnect_while_core_finishes_and_a_fresh_client_reopens tests.integration.agents.sessions.test_response_construction -q
# 9 passed, 135.875s.
```

An initial broader runtime compatibility batch was interrupted during expensive
fixture database migrations; it did not establish a pass and was replaced by
the focused selection above. No exhaustive suite or qualification gate ran.


Additional exact focused commands:

```sh
.venv/bin/python -m unittest tests.integration.agents.session_execution.test_concurrent_worker tests.architecture.conversations.test_accepted_durable_agent_session_adr.AcceptedDurableAgentSessionAdrTests.test_independent_sessions_have_bounded_consumers_and_unchanged_claim_authority -q
# 3 passed, 26.432s at the initial two-test concurrency-module checkpoint.
# The later consumer-failure test was verified separately above.
.venv/bin/python -m unittest tests.architecture.plugins.test_runtime_activation_boundaries.ArchitectureBoundaryTests.test_runtime_loading_imports_are_confined_to_admitted_composition_paths tests.architecture.plugins.test_runtime_activation_boundaries.ArchitectureBoundaryTests.test_private_snapshot_imports_preserve_exact_authority_and_worker_provenance -q
# 2 passed, 3.531s after the exact new loader path was added to the owner guard.
npm --prefix shell/web run test:interaction -- src/modules/agentic/sessions/reconnection.interaction.test.ts src/modules/agentic/sessions/computerApproval.interaction.test.ts src/modules/agentic/sessions/activity.interaction.test.ts src/modules/agentic/sessions/readerFollow.interaction.test.ts
# Final 44 passed, 2.43s; no excluded activity test.
npm --prefix shell/web run typecheck
# Passed.
git diff --check
# Passed.
```

The first architecture batch had 24 passes and one failure because the new
private loader was outside the explicit approved import-owner list. Only its
exact application-runtime path was added, with the ADR-016/118 rationale; the
updated owner guard and new provenance invariant passed. No generic import
allowance was introduced. Scoped Ruff and affected-directory structure checks
also passed.

CONC-06: the pre-existing 512-item activity burst exceeded its unchanged ten-
second test budget (10.81s and 10.39s). Source inspection showed a complete
transcript rebuild per item. DOM rendering now coalesces a synchronous decoded
burst into one microtask while all validated items and cursors are accepted
immediately. Canonical state, stop/terminal transitions and disposal invalidate
pending paints. The final full four-file interaction selection above passes,
including the original burst bound, exact cursor 514 and stale preview fences.

Final integrated check used the completed Core source after a second controlled
restart of only the disposable driver (`driver.py --resume`). The existing
bookmarked browser session renewed its binding without consuming the newly
printed handoff. With its inference held, a second browser page opened another
saved session, inspected the same exact profile and dispatched its own turn.
Both requests overlapped and completed; a browser reload preserved the two
canonical exchanges. Evidence: `restart-two-tabs-evidence.json`,
`final-completed-evidence.json` and `final-session-*.txt` under the rehearsal
root. No profile reauthorization, warning suppression or effect replay was
used to obtain this result.

Cleanup: both rehearsal browser pages closed; driver/Core/model exited 0;
Vite 5273 stopped deliberately with SIGINT (130). The separate visibility-only
fixture's Vite 5286 and pages were also removed. Final
`lsof -nP -iTCP:5273 -iTCP:5286 -iTCP:8877 -iTCP:8878 -sTCP:LISTEN`
returned no listeners (exit 1). Disposable evidence is retained; no live home,
user service, Registry state or paid model was changed.

Remaining limits: this proves four real-plugin sessions and two browser pages,
plus eight-session bounded-transport and six-turn admission regressions; it is
not a large-scale capacity benchmark. Ordinary durable dispatch is bounded to
four consumers, and hosted function-tool turns keep their separate 16-owner
bound. Same-session, physical-computer-resource, exact relevance-route and
lifecycle admission fences remain intentional. Metadata polling amplification
and large-scale background approval polling are not characterized by this
slice. Native browser hide/reveal could not be certified because automation
kept the document visible and its security check denied changing focus
emulation; deterministic visibility, late-response and cleanup tests passed.
No general Python serialization compatibility, provider GPU parallelism,
remote multi-user support or release qualification is claimed.

## Related-conversation warning stability — 2026-09-25

R&D follow-up to the reported blinking error above the composer. Expected:
ordinary loading, safe pre-dispatch deferral and obsolete responses do not
manufacture failures; a confirmed failure remains actionable until a validated
result or authoritative no-routes response proves it resolved. This is bounded
transition coverage, not a claim about every transient network failure.

| Scenario | Baseline / finding | Correction and regression evidence |
| --- | --- | --- |
| WARN-01: failed lookup → unchanged canonical snapshots | Failure cleared its focus key; the next snapshot automatically repeated the same query and could erase the warning. Existing no-retry tests only advanced timers. | Retain the failed focus key. Snapshots cannot retry it; explicit retry/new focus still work. Controller and complete Workspace/alert tests cover stable failure and focus. |
| WARN-02: known failure → indexing pending or stale read | Pending indexing erased the failure before a successful replacement; background inactive snapshots also cleared it. | Preserve known failure through pending/409/inactive refresh. A validated result clears it. Tests cover unavailable, revoked permission and unconfirmed indexing, plus stale replies and release/reactivation. |
| WARN-03: shared query lane busy before dispatch | Both first-page and continuation deadlines began in the queue. A still-current view could expire without dispatch. | Allocate the request deadline when the still-eligible view receives the lane. Real deadline regressions hold the preceding call beyond 20s/8s and then admit exactly once. |
| WARN-04: dispatched continuation times out | Aborted signal made the catch ignore its own failure, preserving current freshness and a reusable cursor. | Keep only a degraded prefix, discard the cursor and retain the failure; no automatic retry. Duplicate queued continuation is fenced. |
| WARN-05: canonical append → next indexing Job not yet admitted | Both message and federation HTTP pipelines returned 503 during normal incremental catch-up. | Read the maintenance owner's bounded scheduling eligibility, existing promoted binding and exact authority. Return 425 only for an unchanged eligible target with a live owner; queries neither plan nor start maintenance. Missing index, stopped owner, invalid/revoked binding, unavailable worker, failed/unknown successor and failed scope enumeration stay unavailable/attention. |
| WARN-06: worker admits/promotes successor during query validation | Strict equality to the prior promoted record could reintroduce 503 while the next generation was proceeding normally. | Accept only exact same route/target/binding/maintenance scope in active, promotion-reserved or promoted state as a deferrable read; preserve invalidation/unknown fences. |
| WARN-07: isolated lookup transport failure → healthy Core | Any network error or 502 retired the entire Shell authority, causing successful renewal and repeated lookup/inventory refresh. | One coalesced, two-second public status read distinguishes reachability from a single failed operation. Keep the original failure; never replay it. 401, expiry, explicit retirement and genuine connectivity loss still retire authority. Focused tests and the final real-browser fault/recovery sequence pass. |

Baseline: the pre-existing three-file Shell selection passed 32 tests. Added
controller regressions then reproduced six failures (same-focus retry, three
pending-after-failure variants, inactive clearing, queued deadline), preserved
in `/private/tmp/branespace-semantic-warning-baseline.log`. Two additional
continuation regressions failed before their correction. The backend HTTP gap
regression also failed with actual 503 versus expected 425 before its patch.

The Shell fix changes the owning state transitions, not alert styling or an
arbitrary debounce. Chrome already retained the same shared alert through a
refresh. Confirmed failures are not hidden because an agent is working.
No permission, exact release identity, canonical source, ranking algorithm,
persistence contract or uncertain-effect retry policy changed. The maintenance
observation is application composition over existing owner facts; there is no
new kernel abstraction, query-triggered indexing or model call.

Focused Shell verification:

```sh
npm --prefix shell/web run test:interaction -- src/modules/agentic/semantic/neighborhood.test.ts src/modules/agentic/semantic/workspaceNeighborhood.interaction.test.ts src/modules/spatial/workspace/module.interaction.test.ts src/host/workspace/composition/WorkspaceIndexingRecovery.interaction.test.tsx
# 53 passed, 2.50s.
npm --prefix shell/web run typecheck
# Passed.
```

Disposable real-interface evidence is under
`/private/tmp/branespace-semantic-warning-20260925`. The normal supervised
`branespace serve` uses a fresh home, staged actual Ollama/Agentic Engine/Memory/
Local Vector/Core Conversations plugins, Core 8877, Vite 5273 and a free loopback
model-protocol fixture on 8878. Setup uses the normal onboarding command, then
exact profile, embedding, indexing and relevance grants through the actual UI.
No live home, user service, paid provider, Registry or active live release is
modified. Safe manifests/versions are retained in `staged-plugins.json`.

The first completed chat produced 16 explicit 425 responses followed by two
200 responses over 34.456s; the Shell loaded zero related results, correctly for
one conversation, with no observed failure panel. The canonical source reached
revision 2 and the actual index promoted generation 2. Evidence:
`first-conversation-evidence.json`. Recovery/failure rehearsal and final backend
verification follow below.

Final backend verification:

```sh
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_indexing_attention_http tests.unit.app.services.relevance.test_production -q
# 27 passed, 17.352s.
.venv/bin/ruff check branespace/app/services/relevance/maintenance/runtime.py branespace/app/services/relevance/query/local_execution.py branespace/app/services/relevance/query/preparation.py branespace/app/services/relevance/runtime/production.py tests/integration/relevance/maintenance/test_indexing_attention_http.py tests/unit/app/services/relevance/test_production.py
# Passed.
```

Independent review found the successor-observation race and the existing
512-active-scope admission gate. Both are included in the final implementation
and negative coverage. Two intermediate successor-race tests initially failed
because the fixture used a SQLite connection from the wrong thread; those are
fixture mistakes, not evidence of a product defect. Final race tests perform
actual admission/promotion on the request thread's own connection. The final
bounded review reported no remaining concrete blocker.

The installed skill's read-only structure checker passed for
`shell/web/src/modules/agentic/semantic`,
`shell/web/src/host/workspace/composition`,
`branespace/app/services/relevance`, and
`tests/integration/relevance/maintenance`, using:

```sh
python3 -B /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root <scope> --json
```

Final source was loaded by restarting only the owned disposable Core after
focused tests passed; saved grants and the bookmarked browser session were
retained, without replaying the completed turn or consuming a new handoff.

The next completed browser turn on the final backend produced 14 explicit 425
responses followed by two 200 responses, with no observed lookup-failure panel.
The real index reached promoted generation 3, indexed through canonical revision
4 (`final-durable-index-evidence.json`). This is a bounded two-turn rehearsal,
not a throughput or indefinite-liveness claim.

Architecture checks also passed:

```sh
.venv/bin/python -m unittest tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_operational_recovery_uses_public_relevance_owner_contracts tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer -q
# 3 passed, 6.255s.
```

The final negative browser check blocked only the disposable tab's related-query
URL using CDP. It exposed another concrete interaction: one failed optional
request invalidated the entire retained Shell authority. Core remained reachable,
renewals succeeded, and inventory recovery repeatedly started another related
query. This was not a provider failure, a Core restart, or an uncertain indexing
effect. The block was removed after preserving the observation; its correction
and final recovery evidence follow below.

The transport correction uses the existing typed public status reader. It does
not establish authority or runtime identity, mint credentials, or release a
managed-restart hold. Protected commands still validate their process-local
bearer in Core; a replacement Core rejects an old bearer with 401. Independent
review against current Accepted ADR-162 and its exact companion found no new
authority contract or effect-replay path.

```sh
cd shell/web
npm run test:interaction -- src/bridge/authority/trustedShellSession.test.ts src/bridge/operational/statusClient.test.ts
# 27 passed, 611ms.
npm run typecheck
# Passed.
```

The two isolated network/502 regressions failed against the baseline before the
fix. Final coverage includes concurrent failures sharing one probe, a stalled
response header or body, malformed status, uncertain mutation responses, and
late replies after 401, expiry or explicit retirement. One existing exact-command
fixture omitted the already-defined `listNativeToolOptions`; its expectation
was repaired without adding a product operation. Structure checks also passed
for `shell/web/src/bridge/authority` and `shell/web/src/bridge/operational`.

Final browser verification on the unchanged disposable home:

- Reloaded the bookmarked session with the final Shell source; both completed
  turns and saved authorizations remained available.
- Blocked only the related-query URL. The shared error panel appeared with
  **Try again**, while command authority remained active.
- Clicked the ordinary conversation **Refresh** control. Canonical session,
  stream and corpus responses were 200; the complete post-failure capture had
  zero repeated lookup requests and zero browser renewals. The same warning
  and control remained visible.
- Removed the block. The warning remained until **Try again** made exactly one
  lookup, received 200, loaded zero related results and cleared the panel.
  There were zero browser renewals during this recovery. Initial page-load
  network capture was truncated by module traffic, so it is not used to claim
  complete startup request counts.

Safe final observations are in `final-browser-recovery-evidence.json`; durable
index evidence is in `final-durable-index-evidence.json`. The temporary tab was
closed, the block removed, the owned Core/model supervisor exited 0, and Vite
exited 130 after Ctrl-C. `lsof -nP -iTCP:5273 -iTCP:8877 -iTCP:8878 -sTCP:LISTEN`
returned no listeners (exit 1). Evidence and the disposable home were retained.

Limits: 110 focused tests in the four selections above passed, plus typecheck,
Ruff and scoped structural checks. No exhaustive suite, release artifact,
compatibility repin or release qualification was run. No live failure trace was
read, so these reproduced paths do not establish the exact cause of every
reported flash. The rehearsal uses actual plugins with a deterministic free
provider-protocol fixture, not paid model compatibility evidence. Vite logged
development hot-reload disposal errors while source changed; an ordinary full
page reload recovered, and hot-reload teardown is not qualified here. Metadata
polling amplification and indefinite worker liveness remain unbenchmarked;
the maintenance observation proves bounded eligibility and thread liveness,
not that arbitrary provider work will eventually finish.

## 2026-09-25 — Stop in the composer

Mode: R&D. Bounded presentation correction requested during the conversation
rehearsal. The existing exact-turn cancellation contract is unchanged.

| Scenario | Expected behavior | Actual result and coverage |
| --- | --- | --- |
| Accepted running turn | Composer Send becomes an accessible Stop icon; activity stays in the conversation without a second Working/Stop toolbar. | Reproduced the old toolbar placement with the focused interaction test before changing source. Final test and real browser pass; the toolbar has computed `display: none` and only Stop is visible in the composer. |
| Cancellation pending and canonical activity refresh | One exact cancellation request; Stop stays disabled while pending and retains its icon and accessible label. | Focused test covers a double click, an unresolved cancellation response, and a canonical snapshot during that response. Browser shows disabled “Stopping when safe…”. |
| Canonical terminal state | Stop disappears and Send returns. | Focused test and normal browser cancellation both pass. The conversation shows “Stopped” / “Cancelled”. |
| Controls or tool preflight | Composer offers the existing cancel-check action and restores Send afterwards. | Both focused preflight tests pass, including icon placement and mutually exclusive visibility. |
| Enter, approval, and reconnect failures | Enter must not trigger Stop; existing approval controls and visible read failures remain available. | Existing relevant suites plus the extended Enter assertion pass. Routine activity and approval text cannot overwrite a visible session read failure. |

The workspace availability projection now owns Send/Stop visibility and pending
labels. Transcript rerenders no longer overwrite the button's icon or re-enable
it while a cancellation request is pending. Shared UIKit icon, circular composer
button styling, tooltip, and accessible labels are retained. No Core, plugin,
permission, cancellation-policy, or persistence changes were needed.

Verification from the repository root:

```sh
npm --prefix shell/web run test:interaction -- src/modules/agentic/sessions/reconnection.interaction.test.ts -t 'replaces composer Send'
# Baseline: 1 failed, 10 skipped (Stop had no composer-footer ancestor).

npm --prefix shell/web run test:interaction -- src/modules/agentic/sessions/reconnection.interaction.test.ts src/modules/agentic/turns/submission.interaction.test.ts src/modules/agentic/turns/runControls.interaction.test.ts src/modules/agentic/profiles/loading.interaction.test.ts src/modules/agentic/functionTools/sendReadiness.interaction.test.ts src/modules/agentic/sessions/activity.interaction.test.ts src/modules/agentic/sessions/computerApproval.interaction.test.ts
# Final: 85 passed, 7 files, 2.12s.

npm --prefix shell/web run typecheck
# Passed.

python3 -B /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root <scope> --json
# Compliant for each scope below; zero errors or violations.
```

Structure scopes: `shell/web/src/modules/agentic/workspace`, `sessions`, `turns`,
`profiles`, and `functionTools` (all relative to the same agentic directory).
Independent read-only review found no introduced cancellation, accessibility,
or visibility blocker.

Disposable integrated browser rehearsal reused the preceding isolated home and
actual staged plugins, with the deterministic free model-protocol fixture:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /private/tmp/branespace-semantic-warning-20260925/driver.py --resume
BRANESPACE_API_TARGET=http://127.0.0.1:8877 npm --prefix shell/web run dev -- --port 5273 --strictPort
```

Opened the retained bookmarked test session in a temporary browser tab. Held
only the fixture inference response, submitted one synthetic message, inspected
the actual rendered layout, then clicked Stop. The running composer contained
one visible action: a 33.59 px square Stop icon button. The normal top toolbar
was absent. Core acknowledged cancellation and the button became disabled with
the label “Stopping when safe…”. Released the fixture response, observed the
canonical cancelled turn, and verified that Send returned while Stop was hidden.
Safe observations are retained in `composer-stop-browser-evidence.json` under
the disposable root.

The test tab was closed and the fixture hold was removed. The owned Core/model
supervisor exited 0 and Vite exited 130 after Ctrl-C. No user service, live home,
paid provider, or active release was changed. This is focused UI conformance
with an actual Core and plugin path, not an exhaustive suite, release
qualification, provider hard-interruption guarantee, or all-device visual audit.


## 2026-09-25 — Global Notification Center

Mode: R&D. New durable local inbox and a common read-only view of existing
background-work owners. ADR-169 records the distinct attention lifecycle and
bounded producer authority; it amends ADR-004 and ADR-016. The initial database
inventory found no general notification inbox: operational failures have a
different recovery lifecycle, and UIKit notifications are transient toasts.

The implementation adds `notifications`, `notification_attention`, and
`notification_projection` through migration 0068. Published/read/dismissed
events, notification branes, and typed evidence remain canonical. Migration
0069 indexes active work and exact conversation-turn Job linkage. Ongoing work
uses owner state and disclosed progress, with no new task ledger or scheduler.
The old generic Job listing capped the oldest 100 records and was unsuitable
for this view; the new query filters active membership before pagination.

| Scenario | Expected behavior | Actual result / regression |
| --- | --- | --- |
| Publish, close/reopen storage, read, dismiss, rebuild | Preserve immutable notice and shared local-operator attention; opening is read-only. | Storage and real HTTP persistence tests pass. Rebuild uses canonical events without rerunning producers. |
| Concurrent attention and repeated publication | Read/dismiss never resurrect state; exact retries deduplicate; changed content or provenance conflicts. | Real two-connection race, rollback, deduplication, and pagination regressions pass. |
| Missing/corrupt projection | Report unavailable, never a false empty inbox. | Missing attention, changed content, and missing historical projection regressions pass. Independent review also reproduced an unchecked missing evidence relation; correction and verification recorded below. |
| Plugin publisher lifetime and attribution | Host fixes exact plugin/release/hook/signal; callback return, failure, cancellation, or timeout revokes publication. | Twelve focused publisher tests and eleven existing lifecycle tests pass, including retained references, bounds, spoofing, and immediate/exclusive database lock contention. |
| Normal plugin lifecycle | Inert discovery; only a pinned admitted hook publishes. | Real install → enable → activate → load → ready-hook test passes, including repeat delivery and source/manifest drift checks. |
| Owner completion versus notification failure | Notice failure cannot fail completed work, change uncertainty, or repeat effects. | Seven Agent/index completion cases pass; existing Agent history and index generation-cutover regressions also pass. |
| Historical Jobs and simultaneous work | Old terminal history cannot hide current tasks; exact linked Turn/Job appears once. | Focused owner-inventory tests cover >100 historical Jobs, keyset pages, queued-before-Job, terminal/unfinished combinations, unknown outcome, changing live pages, and ambiguous linkage. |
| Index and Memory progress | Use current owner counts/phase only; no planning, private-table reads, or provider calls. | Relevance finalization and unknown outcome keep actual source-revision coverage; Memory cancellation remains indeterminate. |
| Authenticated HTTP | Closed bounded inputs; only read/dismiss writes; no origin spoofing or operation execution. | Eight HTTP cases pass, including a migrated real database. Review found `before=01` incorrectly became 503; strict HTTP validation now returns 422 and exact regression passes. |
| Shell refresh and authority change | Standard dialog first in System, stable rows/open details, stale responses rejected, failed reads distinct from empty state. | 57 focused bridge, interaction, menu/focus, and trusted-facade tests pass. TypeScript passes. |
| Unicode plain text | Backend-valid text remains valid through the Shell; HTML remains inert. | Independent review reproduced UTF-16/code-point disagreement. Code-point-aware title/body bounds now pass four bridge cases, including 160/2,000 emoji characters and one-over rejection. |

Bounded scope: one installation-local operator shared by authorized browser
profiles; no remote/multi-user/OS push delivery. Plugins publish only from an
admitted lifecycle hook with exact runtime artifact identity. Arbitrary
scheduled jobs, messaging receivers, and long-lived plugin threads have no
new ambient publisher; model/Memory invocation contexts expose none. Future
background handlers need their own lifetime and authority admission. Core
completion delivery is best effort after owner commit: a crash in that gap can
lose a notice, but cannot repeat its effect. Private progress can be unknown.
Dismissed-history query cost is history-dependent; the independent bounded
probe stayed sub-millisecond at 200 and 1,000 dismissed items. No high-volume
load or release qualification is claimed.

Verification commands/results and integrated browser observations follow.


Focused commands (repository root unless noted):

```sh
.venv/bin/python -m unittest tests.integration.substrate.status.test_notifications -q
# Final: 14 passed, 11.786s, including missing explicit/plugin-origin evidence links.

.venv/bin/python -m unittest tests.integration.substrate.status.test_notification_publication -q
# 12 passed, 12.039s; held IMMEDIATE/EXCLUSIVE lock paths returned within 0.5s.

.venv/bin/python -m unittest tests.integration.extensions.runtime_core.test_plugin_runtime_notifications -q
# 1 passed, 11.587s; real pinned plugin lifecycle.

.venv/bin/python -m unittest tests.integration.substrate.status.test_notification_completions -q
# First run: 6 passed, 1 setup failure while new migration files were changing.
# Exact failed-case rerun passed; two neighboring Agent/index owner regressions
# also passed (3 tests, 34.653s). Seven new completion scenarios verified.

.venv/bin/python -m unittest tests.integration.substrate.operational.test_notifications_http -q
# 8 passed, 16.047s. A later exact leading-zero input test also passed.
# After moving publication under governance, real HTTP persistence passed again.

npm --prefix shell/web run test:interaction -- src/bridge/operational/notificationClient.test.ts src/host/notifications/NotificationCenter.interaction.test.tsx src/bridge/authority/trustedShellSession.test.ts src/host/app/SurfaceHost.interaction.test.ts
# 57 passed / 4 files, 2.28s before the additional Unicode regression.
npm --prefix shell/web run test:interaction -- src/bridge/operational/notificationClient.test.ts
# Unicode follow-up: 4 passed, 360ms.
npm --prefix shell/web run typecheck
# Passed, including Unicode correction.

.venv/bin/python -m unittest tests.architecture.repository.test_accepted_operational_failure_adr tests.architecture.repository.test_project_metadata tests.architecture.repository.test_import_and_core_boundaries -q
# 73 tests, 24.346s: 68 passed, 4 failures, 1 error.
# Fixed this slice's ADR core-heading failure; exact rerun passed.
# Remaining pre-existing issues: three dependency/qualified-input assertions
# disagree about Pillow; ADR-162 is 304 lines against its 300-line guard.

.venv/bin/python -m unittest tests.architecture.application.test_app_service_package_layout.ArchitectureBoundaryTests.test_app_services_use_explicit_package_layout tests.integration.substrate.operational.test_notifications_http.NotificationPersistenceHttpTests -q
# HTTP passed. Layout reports two unrelated earlier modules absent from its
# inventory: onboarding/plugin_readiness.py and operational_failures/query.py.
```

The final correction run contained the three operational/notification ADR
checks, the core ADR heading check, and strict HTTP query input check: five
passed in 1.974s. Kernel import, data-layer import, and SQLite ownership checks
also passed independently (three tests, 5.541s). Existing lifecycle checks:
eleven passed in 0.167s. Scoped Ruff checks, formatting, TypeScript, and diff
checks passed. New packages and affected local directory counts remain within
the skill's limits. The new application package was placed under
`governance/notifications` instead of adding to the already oversized legacy
`app/services` root; no unrelated mass reorganization or exclusions were made.
The broader existing architecture failures above remain explicit, and no
release qualification, compatibility repin, or release build was attempted.

The disposable rehearsal applied only the two new migrations to the stopped
retained test home using:

```sh
.venv/bin/python -m branespace init --home /private/tmp/branespace-semantic-warning-20260925/home
# Applied migrations: 2.
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /private/tmp/branespace-semantic-warning-20260925/driver.py --resume
BRANESPACE_API_TARGET=http://127.0.0.1:8877 npm --prefix shell/web run dev -- --port 5273 --strictPort
```

Sandbox listener attempts first returned EPERM; the authorized isolated-port
commands then ran with the necessary process permission. Actual staged Core,
Ollama, Agentic, Memory, and Local Vector plugins used the deterministic free
local model fixture. No cloud model or user home was used.

Initial browser observations: Notification Center is first above Modules;
Ongoing work showed Agent work and real indexing at 5 of 6 source revisions.
After releasing the bounded fixture embedding response, a “Local index updated”
notice appeared. Explicit Mark as read changed its state, Dismiss removed it
from the inbox, and Show dismissed retained it with zero unread. A second tab
saw that same state alongside later Agent completion and index-promotion
notices. A screenshot exposed an unstyled refresh SVG; the panel now uses the
standard UIKit reset icon. The run completed, indexing drained, and the owned
Core/model supervisor stopped with exit 0. Safe first-run evidence is retained
in `notification-active-baseline.json` and `notification-completion-evidence.json`
under that disposable root.

The same rehearsal found an early-run duplicate: the conversation Turn's Job
link is populated after result publication, while an internal sequential Job
already exists. The first inventory therefore displayed both. This is a real
integration defect, not a completed-history fixture issue; the exact host-owned
invocation reservation provides the candidate linkage for the correction.
Final correction/rehearsal evidence follows below.


The inventory plus existing Memory status extraction command completed before
the early-link correction:

```sh
.venv/bin/python -m unittest tests.integration.substrate.runtime.test_background_work tests.integration.memory.revectorization_lifecycle.test_memory_revectorization_status -q
# 15 passed, 346.839s. No provider calls; fresh-home state-matrix setup dominates.
```

During the owned Core shutdown, the open browser panel remained mounted and
showed “Notifications are unavailable. Reconnect to Core to inspect the inbox.”
It did not show a false empty inbox or claim work completion. The standard reset
icon was visually confirmed. TypeScript passed again after that icon correction.

The early-link correction uses the existing closed conversation command
reservation, sequential delegation, sealed binding, and Run identity. It adds no
time-based inference or durable execution fact. Query-plan inspection confirmed
indexed command namespace, Turn, delegation invocation, and Job lookups. Exact
ambiguity checks include terminal Turns that claim a completed Job still linked
to an active Turn. Verification:

```sh
.venv/bin/python -m unittest tests.integration.substrate.runtime.test_background_work_early_link tests.integration.substrate.runtime.test_background_work.BackgroundWorkTests.test_ambiguous_and_mismatched_owner_links_fail_closed tests.integration.substrate.runtime.test_background_work.BackgroundWorkTests.test_old_completed_history_does_not_consume_active_page_and_reads_are_read_only -q
# 3 passed, 37.546s.
.venv/bin/python -m unittest tests.integration.substrate.runtime.test_background_work.BackgroundWorkTests.test_ambiguous_and_mismatched_owner_links_fail_closed -q
# Added completed-Job/terminal-Turn ambiguity assertion: 1 passed, 11.786s.
.venv/bin/python -m unittest tests.integration.extensions.runtime_core.test_plugin_runtime_lifecycle
# Existing lifecycle compatibility: 11 passed, 0.167s.
```

After restarting only the owned disposable Core/model fixture, the still-open
Notification Center recovered its two unread notices and the earlier explicitly
read/dismissed notice. Reloading the bookmarked disposable conversation restored
its history. A second synthetic turn then showed exactly one Agent row with its
real Job/Run identities alongside indexing at **7 of 8 source revisions**, both
through the application reader and the browser panel. Releasing the bounded
fixture pauses produced a new Agent completion notice. Safe corrected work
evidence is `notification-active-corrected.json` under the same disposable root.

The final promotion emitted “Local index updated” at 15:50:08 local time. The
browser then showed zero ongoing items; the final read-only capture confirmed
four unread notices and one retained dismissal. The complete safe projection is
`notification-final-evidence.json`. All fixture pause files were removed. The
owned Core/model driver exited 0, the owned Vite process stopped on SIGINT
(exit 130), both temporary browser tabs were closed, and `lsof -nP -iTCP:8877
-iTCP:8878 -iTCP:5273 -sTCP:LISTEN` found no remaining listeners. The live home,
user servers, active releases, and permissions were untouched.

Bounded remaining limitation: legacy sequential early linkage is covered by the
new bridge, and function-tool Turns already record their links. An ordinary
single-Move Run uses a different early-link contract and may show two owner
records until its explicit Turn linkage settles. No guessed identity is used to
hide that gap. Provider-private activity remains outside the shared inventory;
the panel reports only existing owner-disclosed work. High-volume inbox
performance and release qualification were not established by these tests.


## 2026-09-25 — Notification unread badges

Mode: R&D. Previously the Notification Center fetched its unread count only
while open; its System menu item had no badge. The System trigger and first
menu item now share a neutral Kobalte `Badge`, separate from the operational
issue count. A confirmed zero hides both notification badges.

The existing notification controller remains the single observation owner.
Closed-panel reads use the existing endpoint with `limit=1`, preserving the
global unread count without fetching background work or replacing a retained
history page. Visible closed panels poll every 15 seconds; open panels retain
their 5-second cadence. Focus/visibility recovery and attention settlement
refresh the count. Hidden pages stop polling; each read has an 8-second deadline
and stale-response, authority, and disposal fences. Failures retain the last
known count with explicit unavailable wording. No opening, poll, or refresh
marks notices read or repeats an attention command.

Focused verification:

```sh
npm --prefix shell/web run test:interaction -- src/host/notifications/unread.interaction.test.tsx src/host/notifications/NotificationCenter.interaction.test.tsx src/bridge/operational/notificationClient.test.ts src/host/app/SurfaceHost.interaction.test.ts
# 41 tests passed, 4 files, 2.70s.
npm --prefix shell/web run test:interaction -- src/host/notifications/unread.interaction.test.tsx src/host/notifications/NotificationCenter.interaction.test.tsx src/bridge/operational/notificationClient.test.ts
# After review correction: 16 tests passed, 3 files, 2.17s.
npm --prefix shell/web run typecheck
# The badge fixture's missing appearance defaults were corrected.
# Remaining errors are outside this slice: feedbackControls.interaction.test.ts
# lines 15 and 54 have Promise<unknown> mocks instead of FeedbackAssessment.
git diff --check
# Passed.
```

Coverage includes count changes with the center closed, zero, independent red
issue counts, retained failures, older global revisions, late responses from
replaced authority, hidden/disposed polling, hanging reads, and an attention
command settling after the panel closes. Review removed a proposed comparison
between per-notification attention revisions and the page's global event
sequence; only like-for-like page revisions are ordered. Scoped structure
checks passed for `host/notifications`, `host/app`, and `bridge/operational`.

Disposable browser rehearsal used the real ProductSurfaceHost, SystemMenu,
Notification Center, and UIKit with in-memory notification operations:

```sh
node /private/tmp/branespace-notification-badges-20260925/server.mjs
```

On isolated port 5374, both neutral badges showed 3. A synthetic publication
changed the open System menu badge to 4 without opening the center or closing
the menu. Mark as read reduced the count to 3; dismissing another and closing
the panel left the System trigger at 2. Screenshot inspection confirmed the
standard neutral badge styling. The temporary browser tab was closed, the
owned Vite server exited 0 on SIGINT, and `lsof -nP -iTCP:5374 -sTCP:LISTEN`
found no listener. No live Core, home, model call, or database migration was
used. This is focused Shell verification, not release qualification.

## 2026-09-25 — Compact semantic particle cards

Mode: R&D. Presentation-only correction for the related-message and record
cards. The screenshot and source showed a filled `br-button` nested inside each
card, inherited centering, and a grid with a 160px minimum card height, 16px card
padding and 24px field padding. No provider or retrieval contract changed.

Cards now have one theme-token surface, a left-aligned icon/title/snippet grid,
quiet circular UIKit feedback icons, and shared portaled tooltips for type and
provenance. User messages use the message icon, assistant messages the spark,
and domain records the layers icon with the owner-supplied type in the tooltip.
Keyboard focus exposes the same description; opening remains a separate explicit
action. Duplicate or empty snippets are hidden. The dedicated grid uses an 80px
minimum card height, 10px/12px card padding, 12px field padding, and two-line
snippets. Thumbnails retain their complete proportions inside a bounded 72px
preview. Grid hover no longer scales cards into neighboring rows. Ambient
placement, source identity, ranking, navigation and feedback contracts remain.

| Scenario | Expected | Result |
| --- | --- | --- |
| Text and short greeting cards | Compact, consistent alignment; no white inner panel or repeated type heading | Browser: 80px greeting cards and approximately 111px two-line cards, transparent inner button, no horizontal overflow. |
| Type/provenance disclosure | Available on keyboard focus without opening a record or conversation | Interaction test and browser pass; shared tooltip appears outside the clipped card. |
| Feedback and opening | Voting does not navigate; existing selected state, strength and clear behavior survive | Focused tests pass; browser saved and cleared a synthetic vote, then independently opened the synthetic record. |
| Theme and width changes | Readable themed surfaces and a compact single-column layout | Browser checked Pearl, Lunar and Eclipse, two columns and a 360px card column. |
| Pagination, media, and stale projections | Smaller cards still paginate by measured height; preview proportions and freshness gates remain | Relevant interaction and CSS suites pass. |

Verification from the repository root:

```sh
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/semanticCards.interaction.test.ts src/modules/spatial/records/feedbackControls.interaction.test.ts src/modules/spatial/records/domainRecordSpatial.integration.test.ts
# 12 passed, 3 files, 1.78s.
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/mediaPresentation.interaction.test.ts src/modules/spatial/workspace/spatial.css.test.ts
# Media: 11 passed. Two CSS expectations still described the old large-card recipe.
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/spatial.css.test.ts
# After updating those recipe expectations: 16 passed, 356ms.
npm --prefix shell/web run typecheck
# Passed.
```

Total: 39 focused tests passed. Pagination fixtures were resized to retain the
reveal-before-fetch boundary with the smaller cards. Two older status assertions
were corrected to locate the existing composer-owned notice outside the spatial
container. No notice ownership changed in this slice. The existing jsdom
`Window.scrollTo` diagnostic did not fail the tests.

The disposable UI rehearsal used the actual `SpatialCards`, `SpatialChrome`,
`SpatialReaderLayout`, feedback controls, and UIKit styles with synthetic
projection data and in-memory feedback operations. Its source is retained in
`/private/tmp/branespace-particle-cards-20260925`; command:

```sh
node /private/tmp/branespace-particle-cards-20260925/server.mjs
```

Only isolated port 5373 was used. The temporary browser tab was closed and the
owned Vite process exited 0 after SIGINT. No live home, user server, permission,
plugin activation or paid model was touched. This was a browser component
rehearsal, not another Core/plugin lifecycle or release-qualification run.

Scoped structure checks passed with zero errors/violations for spatial
`presentation`, `workspace`, `records`, and UIKit `components/icon` using the
installed skill's `check_repository_structure.py --root <scope> --json`.
Final diff review checked shared-control ownership, preserved action boundaries,
accessible labels, hidden states, and CSS/layout measurement agreement. Full 3D
texture rendering and physical touch devices were not requalified.

## 2026-09-25 — Standard profile wizard step menu

R&D scope: Settings → Profiles → Edit profile → footer step selector.
The popup already used Kobalte DropdownMenu, but its items rendered through
UIKit Button. The browser reproduced separate, content-width buttons with 1px
borders inside the menu (approximately 64–141px wide in a 208px popup).

The shared ProfileWizard now uses ordinary DropdownMenu.Item with the existing
`br-menu-item` recipe. Wrapping the text in a span lets the shared menu recipe
align the current-step checkmark at the opposite edge. No new CSS or menu
implementation was added. Test helpers now distinguish menu steps from buttons
and inspect the actual trigger for navigation availability.

| Scenario | Expected behavior | Actual evidence / final status |
| --- | --- | --- |
| Open step selector | Standard full-width menu rows; no individual button borders | Browser: all six rows share the same width, 0px borders and `br-menu-item` styling. Fixed and verified. |
| Keyboard step selection | Arrow navigation and Enter change the step without saving or losing the draft | Browser navigated Purpose → Agent & model → Memory; draft preserved, save count 0. Regression passes. |
| Escape in popup | Close the menu, retain editor, return focus to trigger | Browser: trigger collapsed and focused; one editor dialog, no discard confirmation. Pass. |
| Saving and theme styling | Navigation disabled during saving; popup uses shared theme styles | Browser: disabled trigger during synthetic save; Pearl and Lunar visually inspected. Pass. |
| Existing profile workflows | Validation, draft retention, cancellation and saving keep their behavior | 68 focused tests pass across the wizard, editor and settings panel. |

Exact verification commands from the repository root:

```sh
npm --prefix shell/web run test:interaction -- src/host/system/profiles/configuration/ProfileWizard.interaction.test.tsx
# Before fix: 5 passed, new standard-menu regression failed as expected.
# After fix: 6 passed, 1.43s.
npm --prefix shell/web run test:interaction -- src/host/system/profiles/functionTools/FunctionToolProfileEditor.interaction.test.tsx src/host/system/profiles/functionTools/FunctionToolProfilesPanel.interaction.test.tsx
# 62 passed, 10.53s.
npm --prefix shell/web run typecheck
# Passed.
python3 -B /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/host/system/profiles/configuration --json
python3 -B /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/host/system/profiles/functionTools --json
# Both scoped checks passed; no exclusions or exceptions.
node /private/tmp/branespace-profile-step-menu-20260925/server.mjs
# Disposable browser rehearsal on isolated port 5373 using actual ProfileDialog,
# ProfileWizard and shared styles with synthetic, in-memory state.
```

The browser fixture initially imported a second Solid runtime by an absolute
package path, which prevented its synthetic state from updating. Changing its
imports to the same deduplicated Solid runtime resolved that fixture issue;
keyboard selection and draft/save observations above use the corrected fixture.

Final diff review checked menu ownership, portal placement inside the dialog,
ARIA current-step semantics, preserved callbacks and unrelated working changes.
The owned browser tab was closed and the fixture server stopped. No live home,
user service, saved profile or model call was touched. This is focused UI R&D,
not release qualification; no backend or exhaustive suites were run.

## 2026-09-25 — Particle feedback without foreground reloads

R&D scope: thumbs up/down, strength and clear on related-message and related-record
cards. The click path invalidated the entire candidate corpus immediately, and
the subsequent canonical feedback event caused another invalidation. Both used
the same stale/loading presentation as a conversation or authority change.

Feedback now updates the selected control immediately while its save remains
pending. Only that card's feedback controls wait; other cards and the composer
remain usable. Pending and successful status is announced without a visible
status row; an unconfirmed save still displays its error. The strength selector
uses its intrinsic width, avoiding an extra row and card-height jump.

The canonical corpus observation now supplies a content-free `feedback_only`
flag. A single data-layer statement reads the overall and non-feedback event
watermarks coherently. The flag is true only if every relevant change since the
requested cursor is feedback. Missing legacy metadata, mixed changes, reconnects
and failed observation retain the conservative catalog/freshness behavior.
Feedback changes do not reload the session catalog. Message and record owners
refresh ranking in the background for the same eligible focus, replacing the
result only when the current read succeeds. The immediate duplicate invalidation
was removed. No provider ranking algorithm, permission, durable feedback identity
or effect retry policy changed; Accepted ADR-166 remains the governing boundary.

| Scenario | Expected behavior | Evidence / result |
| --- | --- | --- |
| Two votes while saves are pending | Immediate pressed states, independent saves, usable composer and other cards | Interaction regression and disposable browser pass. |
| Canonical feedback notification | One coalesced ranking refresh, no catalog reload or foreground loading transition | Host observer, message/record owner tests and browser pass. |
| Feedback plus deletion/lifecycle change | Do not classify the interval as ranking-only | Real SQLite/HTTP regression and bridge validation pass. |
| Slow refresh, pagination and newer votes | Retain current cards; fence stale continuations; coalesce/discard superseded results | Message and record regressions pass. |
| Focus or authorization changes during refresh | Retire the old request and apply normal currentness checks | Focused owner tests pass. |
| Ranking notification precedes save receipt | Inspect the new exact feedback subject; never transplant the previous receipt | Feedback-control regression passes. |
| Unconfirmed save or failed ranking read | Surface the failure; do not silently repeat an uncertain mutation | Focused error regressions pass. |

Exact verification commands from the repository root:

```sh
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/semanticCards.interaction.test.ts src/modules/spatial/workspace/spatial.css.test.ts src/modules/spatial/records/feedbackControls.interaction.test.ts src/host/workspace/runtime/sessionCorpusObserver.test.ts src/host/workspace/runtime/spatialCandidateCorpus.test.ts
# 37 passed, 5 files, 2.07s.
npm --prefix shell/web run test:interaction -- src/modules/spatial/records/feedbackControls.interaction.test.ts
# After adding the receipt/subject race regression: 6 passed, 1.82s.
npm --prefix shell/web run test:interaction -- src/modules/agentic/semantic/neighborhood.test.ts
# 32 passed, 421ms.
npm --prefix shell/web run test:interaction -- src/modules/agentic/semantic/workspaceNeighborhood.interaction.test.ts src/modules/agentic/semantic/relatedMedia.interaction.test.ts src/modules/agentic/semantic/surface.test.ts
# 19 passed, 1.70s.
npm --prefix shell/web run test:interaction -- src/modules/spatial/records/neighborhood.test.ts src/modules/spatial/records/domainRecordSpatial.integration.test.ts
# 16 passed, 2 files. Existing jsdom Window.scrollTo diagnostic was non-failing.
npm --prefix shell/web run test:interaction -- src/bridge/agents/agenticSessionClient.test.ts
# 65 passed, 485ms.
npm --prefix shell/web run typecheck
# Passed after correcting generic Promise types in the new test fixtures.
.venv/bin/python -m unittest tests.integration.agents.sessions.test_http_session_activity.CorpusRevisionFeedbackTests
# 4 passed, 49.363s; includes durable-feedback wakeup and mixed-event classification.
.venv/bin/python -m unittest tests.integration.agents.sessions.test_http_session_activity.CorpusRevisionFeedbackTests.test_a_waiting_client_wakes_on_durable_feedback tests.architecture.repository.test_accepted_contextual_feedback_adr tests.architecture.conversations.test_conversation_context_boundaries
# 17 passed, 16.155s.
.venv/bin/python -m unittest tests.integration.agents.sessions.test_http_session_activity.HttpDurableAgentSessionTests.test_corpus_revision_tracks_session_and_runtime_lifecycle_facts_only tests.integration.agents.sessions.test_http_session_activity.HttpDurableAgentSessionTests.test_corpus_revision_http_wait_is_authorized_bounded_and_metadata_only tests.integration.agents.sessions.test_http_session_activity.HttpDurableAgentSessionTests.test_corpus_revision_http_read_failure_is_sanitized_unavailable tests.integration.agents.sessions.test_http_session_activity.HttpDurableAgentSessionTests.test_corpus_revision_http_wait_finishes_when_request_drain_starts tests.integration.agents.sessions.test_http_session_activity.HttpDurableAgentSessionTests.test_corpus_revision_client_disconnect_is_not_task_cancellation
# 5 passed, 12.538s.
```

Known baseline gap: the broader `test_http_session_activity -k corpus` selection
also ran `test_corpus_revision_http_task_cancellation_propagates`, which failed
because the already-modified ASGI middleware returns a sanitized 503 instead of
propagating the expected `CancelledError`. Its assertion and middleware were left
unchanged by this slice. This is not a passing whole-module or release gate.

The browser component rehearsal uses actual spatial cards, layout, feedback
controls, message neighborhood owner, query lane, corpus monitor and UIKit styles
with synthetic records and deferred in-memory operations. Its source is retained
at `/private/tmp/branespace-particle-feedback-20260925`; started with
`node /private/tmp/branespace-particle-feedback-20260925/server.mjs` on isolated
port 5373. With two saves and the ranking refresh held open, five cards remained
usable, two votes stayed selected, composer text survived, and another record
could be opened. Completion applied one result without a loading screen. Actual
record-owner coordination is covered by the focused tests; the fixture does not
claim real-plugin or paid-provider qualification.

The final browser check caught a further interruption: completing the refresh
dropped focus from a retained thumbs-up control to the page body. Card sync and
layout temporarily hid retained cards, and the grid's order comparison still
looked for button cards after their conversion to articles. It consequently
detached every card on every layout. Retained eligible cards now stay mounted
and visible; a real reorder restores focus only to a still-visible, eligible
control. Removed/ineligible cards are not refocused. A full reload of the stable
fixture verified completion with five visible cards, one selected vote, exactly
two total queries (initial plus refresh), current freshness and keyboard focus
still on the same thumbs-up control. An intervening HMR reload was excluded from
that final result.

```sh
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/semanticCards.interaction.test.ts
# 9 passed, 1.74s; actual feedback control, stable DOM identity, reorder and removal.
npm --prefix shell/web run test:interaction -- src/modules/spatial/records/domainRecordSpatial.integration.test.ts src/modules/spatial/workspace/spatialNavigation.interaction.test.ts src/modules/spatial/workspace/mediaDecoding.interaction.test.ts
# 29 passed, 4.84s; existing non-failing jsdom Window.scrollTo diagnostic.
npm --prefix shell/web run typecheck
# Final layout change: passed.
.venv/bin/ruff check branespace/data_layer/sqlite/agents/conversation_turns/corpus_revision.py branespace/app/services/agents/sessions/__init__.py branespace/app/services/agents/sessions/projections/corpus_revision.py branespace/app/server/features/agents/agent_sessions/composition.py branespace/surfaces/http/features/agents/agent_sessions/contracts.py branespace/surfaces/http/features/agents/agent_sessions/schemas.py branespace/surfaces/http/features/agents/agent_sessions/routes.py tests/integration/agents/sessions/test_http_session_activity.py
# All checks passed.
```

Scoped skill structure checks passed for the affected backend conversation
projection/HTTP/test packages, bridge/contracts, message semantics, spatial
records/workspace/presentation and host runtime/composition, with no exclusions.
Final scoped diff checks passed. Review confirmed SQL remains in the data layer,
feedback remains canonical, plugin ranking remains plugin-owned, and unrelated
working-tree changes were preserved. The temporary tab was closed; the owned
Vite process exited 0 after SIGINT and port 5373 had no listener. No live home,
user service, permission, plugin activation or model call was changed. Core
restart and Web Shell refresh are needed to load both sides of the new metadata
projection. Full suites, real-plugin lifecycle rehearsal and release qualification
were not rerun for this focused feedback/UI slice.

### Follow-up — keep feedback controls on one line

The user requested a guaranteed single row after observing the strength selector
and clear control below the thumbs. Replaced the wrapping flex layout with four
grid columns; only a visible error/status message spans a separate row. Existing
UIKit control sizes and feedback behavior remain unchanged. The disposable
browser fixture verified negative feedback in wide and narrow layouts: at a
334px inner row width, controls measured 30/30/81/30px, and all four shared the
same vertical center. The wide layout also had identical control centerlines.

`npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/spatial.css.test.ts`
passed all 16 tests (455ms); scoped `git diff --check` passed. This was a CSS-only
change; no backend tests or release gates were run. The test tab was closed and
the owned port-5373 fixture server exited 0. No user service or home was changed.

## 2026-09-25 — Orbit release must not select a particle

R&D scope: the accelerated spatial renderer's pointer gesture boundary. The
click handler ray-picked the release position before checking any drag history;
only the central source-shell action had a movement threshold. A focused
renderer regression reproduced a drag starting on empty space and ending over
a source particle: its `aria-pressed` incorrectly became true.

A renderer-local gesture tracker now rejects the click following an orbit/pan
gesture before ray-picking or native card handlers run. It retains movement
beyond 5 CSS pixels even after returning to the press point, checks the release
position, observes captured movement outside the scene, and rejects cancelled
and multiple-pointer gestures. Observation never prevents camera controls from
receiving their gesture. A fresh ordinary click and keyboard activation remain
available; listeners are removed with the renderer's existing abort lifecycle.

Verification from the repository root:

```sh
npm --prefix shell/web run test:interaction -- src/modules/spatial/scene/renderer/threeRenderer.sources.test.ts -t 'keeps colliding'
# Before fix: regression failed, particle selected after drag.
npm --prefix shell/web run test:interaction -- src/modules/spatial/scene/renderer/pointerGesture.test.ts src/modules/spatial/scene/renderer/threeRenderer.sources.test.ts src/modules/spatial/scene/renderer/threeRenderer.test.ts
# After fix: 21 passed, 660ms.
npm --prefix shell/web run test:interaction -- src/modules/spatial/scene/renderer/pointerGesture.test.ts
# After strengthening disposal coverage: 7 passed, 308ms.
npm --prefix shell/web run typecheck
# Passed.
python3 -B /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/modules/spatial/scene/renderer --json
# Compliant: 12 entries, largest source 979 lines, no exclusions.
```

The existing source-shell drag test now expects the synthetic click to be
cancelled, and one older test's generic pointerdown Event was corrected to a
MouseEvent with actual pointer coordinates/button fields. Other source focus,
occlusion and renderer tests remain passing.

The disposable browser fixture at
`/private/tmp/branespace-particle-feedback-20260925/orbit.html` used the actual
renderer, real OrbitControls and WebGPU with three synthetic sources. A real
mouse drag changed the camera transform while leaving every source unselected;
an intentional subsequent click selected Alpha. The precise release-over-source
case is covered by the renderer regression with real Three.js geometry and
mocked GPU/controls. Physical touch devices were not exercised. The temporary
browser tab was closed and the owned port-5373 server exited 0. No user service,
Core home or model was touched. Final scoped diff checks passed; no backend or
release-qualification suites were run. Web Shell refresh loads this fix.

Browser verification limitation: the fixture's WebGPU console reported multiple
Three.js instances and repeated unsupported `THREE.LineLoop` rendering for
topology guides. Camera movement and source selection were observable, but this
rehearsal does not qualify WebGPU guide rendering. Those warnings were not
suppressed or addressed by the pointer-gesture change.

## Retained related-conversation query incidents — 2026-09-25

R&D diagnosis of four Operational status issues reported after a Core restart.
The live home and services were inspected read-only. No live query, recovery,
permission change, model invocation, restart, or incident dismissal was performed.

| Scenario | Expected | Observed / evidence | Remaining gap |
| --- | --- | --- | --- |
| Restart with unresolved query receipts | Preserve exact uncertain outcomes and their operational history | Four `relevance.query` operations for `ai.branespace.core.conversations` through Local Vector ended `outcome_unknown`, all with `relevance.invocation.response_revalidation_unavailable`. Recorded at 16:14:54, 16:15:18, 16:15:46 and 16:16:18 Prague; current Core began at 16:28:12. Each has one observation and no recovery. Read-only recheck still returned the same four, with no newer failure. | Restart cannot resolve these historical records. No query-specific settlement proof or recovery was invented. |
| Distinguish failed stage from indexing/permission/transport | Attribute only what recorded evidence supports | Each query took about 0.7–1.1 seconds. This code is reached after a structurally valid provider response, but combines final route/focus/generation, release/embedding-plan and canonical-claim checks. The current message index is promoted generation 4, through revision 6, last changed at 11:49:37 UTC. | The receipts do not retain the exact failing subcheck or rejected response. No exact historical root cause is established. |
| Normal query with actual plugins and no related conversation | Accept validated empty result | Copied synthetic prior rehearsal home; actual activated Local Vector and Ollama plugins; loopback metadata fixture. Production query accepted zero claims; lane, binding and canonical-claim checks all returned current. | This does not reproduce the live incident. |
| Normal query with actual plugins across several conversations | Authorize exact scope, index through the ordinary maintenance owner, accept current claims | Separate copied synthetic multi-session home; normal exact query/embedding/maintenance ceremonies, worker transitions through promotion. Production query accepted ten claims. One embedding protocol call went only to the deterministic loopback fixture. | Uses the synthetic Granite target, not the user's Nomic target or historical rejected candidates. |
| Shell refresh after dispatched query failure | Do not silently replay a failed operation on unchanged snapshots | Existing focused controller tests passed: 47 tests, 1.31s. Query/operational settlement events do not advance the observed conversation corpus cursor. | The four recorded invocations cannot be attributed to specific browser actions from available evidence. |

Exact focused commands:

```sh
cd shell/web && npm run test:interaction -- src/modules/agentic/semantic/neighborhood.test.ts src/modules/spatial/records/neighborhood.test.ts
# 47 passed, 1.31s.
.venv/bin/python /private/tmp/branespace-query-revalidation-20260925/probe.py
# Accepted, zero claims; four loopback /api/show calls; exit 0.
.venv/bin/python /private/tmp/branespace-query-revalidation-20260925/probe_multiple.py
# Exact grants and maintenance promotion; accepted ten claims;
# 85 loopback /api/show calls, one loopback /api/embed call; exit 0.
```

Probe output is in `baseline.log` and `multiple-baseline.log` in the same private
scratch directory. Intermediate probe setup failures (sandbox socket binding,
a session DTO field name, and selecting the maintenance rather than embedding
binding digest) were diagnostic harness mistakes, not product failures. Final
probes closed their loopback server, joined their fixture thread and exited;
port 8878 was verified free. The user's Core PIDs 72640/72645 were left running.
No product source fix, release qualification, claim of reproduced live failure,
or proof of recovery is made by this slice.

Read-only browser confirmation on the existing user tab (no navigation/reload):
System menu displays `Operational status: Alternate · 4`; the conversation also
already has four related results loaded. No lookup retry or prompt was submitted.
The System menu was closed again, preserving the user's draft and selection.
This confirms visible retrieval results coexist with retained unresolved
incidents; it does not establish the historical rejected response's validity.

## Contract-owned operational recovery — 2026-09-25

R&D implementation following owner approval. No live home, service, plugin
release, permission or incident was changed. The user's planned environment reset
remains theirs to perform. This is bounded conformance evidence, not release
qualification or exhaustive coverage.

The shared kernel failure service already supplies event-backed conditional
resolution, exact episode/revision checks, and pending/unknown recovery fences.
It needed no vector-specific rule or new generic recovery engine. Operation
owners now provide better completion and current-availability evidence through
that existing service. ADR-167's accepted amendment, reciprocal ADR-156 metadata
and the decision register document the distinction between a known withheld
response and an uncertain effect. No plugin implementation or model list changed.

Two concrete gaps were corrected. Maintenance startup previously skipped known
failed episodes even when a current promotion proved recovery; two new tests
failed before this correction. Query settlement previously called all dispatched
release-validation failures unknown. A connectionless host-local read with a
typed returned response, revoked execution context and proved child completion
can now record `response_rejected`, retaining its exact diagnostic stage. A
separate later authorized complete/current query can resolve known availability
for the same conversation, route/release and authority scope. Each invocation
retains its original focus digest and terminal receipt. No query is automatically
repeated to collect proof.

| Sequence / risk | Expected and actual result | Regression / evidence |
| --- | --- | --- |
| Known indexing failure, promotion commits, resolution publication is missed, owner restarts | Current matching promotion resolves the known episode. Same-job and safely invalidated predecessor/successor cases pass. | `test_relevance_settlement`: 13 passed; two cases were red before the fix. |
| Changed authority, source/current binding or newer observation during recovery | No stale promotion clears the failure. Unknown operations still require their own accepted abort/history proof. | Maintenance settlement adversarial cases pass; no automatic worker replay. |
| Generic catalog completion beside an unrelated uncertain delivery | Only the exact captured catalog episode resolves; history survives restart and projection rebuild. Pending/unknown repair requests cannot be bypassed. | Two added generic `test_operational_failures` cases pass using unrelated example owners. |
| Typed query response rejected at final release validation | Preserve unavailable result and a closed diagnostic; mark known rejection only with private host completion proof. | Context/invocation/coordinator: 34 passed. Caught callback errors, `BaseException`, retained context, child threads, failed revocation, timeout/late return, and opaque connection custody do not gain proof. |
| Known rejection followed by valid result in another conversation or authority/route | Incident remains active. | Query settlement tests and actual-plugin rehearsal pass. |
| Known rejection followed by independently authorized current query in same conversation | Resolve captured availability episode, preserve original rejected receipt; recurrence creates another episode. Focus advancement is allowed without claiming the earlier withheld response valid. | Query settlement tests; real Local Vector/Ollama production query interface returns Alternate → Alternate → Normal. |
| Partial/stale/unavailable result; changed settings, lifecycle, connection or grants at settlement | No availability proof. Final settlement reads local dependencies without model/planner/provider calls. | Production guard tests plus settlement tests pass. Actual transaction guards took 66.2ms and 57.8ms with zero protocol calls. |
| Newer observation races with successful query, or resolution publication fails | Revision fence retains newer issue. Receipt and operational observation/resolution commit atomically; publication failure rolls back receipt and withholds Normal. | Query settlement: 9 passed. |
| Legacy migration/restart and separate uncertain invocation beside known availability | Preserve legacy state verbatim; absent conversation/proof defaults remain absent/false. Later success does not clear independent unknown. | SQLite migration/receipt: 12 passed; query settlement retains independent unknown. |

Focused verification commands and final results:

```sh
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_query_settlement -q
# 9 passed, 109.930s.
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement
# 13 passed, 15.355s.
.venv/bin/python -m unittest tests.integration.relevance.federation.test_query_operations_sqlite -q
# 12 passed, 24.887s.
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_provider_context tests.unit.app.services.relevance.test_invocations tests.unit.app.services.relevance.test_coordinator -q
# 34 passed, 0.550s (final connection-custody restriction).
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_production -q
# 11 passed, 0.013s.
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_preparation.ProductionRelevanceQueryServiceTests.test_authority_local_response_requires_matching_post_query_readiness tests.unit.app.services.relevance.test_preparation.ProductionRelevanceQueryServiceTests.test_host_projection_currentness_is_core_local_and_reader_backed tests.unit.app.services.relevance.test_preparation.ProductionRelevanceQueryServiceTests.test_host_projection_response_fails_closed_when_maintenance_grant_drifts -q
# 3 passed, 34.869s.
.venv/bin/python -m unittest tests.integration.substrate.status.test_operational_failures.OperationalFailureTests.test_owner_proof_resolves_only_its_exact_episode_across_restart_and_rebuild tests.integration.substrate.status.test_operational_failures.OperationalFailureTests.test_direct_owner_resolution_cannot_bypass_unsettled_recovery -q
# 2 passed, 12.289s.
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries tests.architecture.repository.test_accepted_operational_failure_adr tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound -q
# 43 passed, 29.734s.
.venv/bin/python -u /private/tmp/branespace-owner-recovery-20260925/rehearse.py > /private/tmp/branespace-owner-recovery-20260925/rehearsal.log 2>&1
# Passed, exit 0. Synthetic disposable home; actual activated plugins; loopback fixture only.
```

The final rehearsal used a copied synthetic prior home, ordinary owner
authorization/maintenance/query interfaces and an injected final claim-validation
failure. Three distinct query receipts took 1.078–1.130s. Current indexed focus
reuses its stored vector, so this path made zero embedding calls; normal
preparation made 22 `/api/show` and 44 `/api/tags` requests only to the local
fixture. Status reads and atomic recovery guards made none. Original rejection
remained terminal with exactly observed/resolved failure history. Fixture PID
98046 exited 0, its thread stopped, and port 8878 had no listener afterward.
Earlier harness-only failures (sandbox socket denial and an incorrect expectation
of one embedding call) remain in separate scratch logs. No live browser mutation
or new Shell implementation was necessary for this owner-side correction.

Scoped Ruff checks/format checks and `git diff --check` passed. The structure
checker passed eight affected query/runtime/operational/data/domain/test scopes;
no exclusions beyond generated bytecode, no new structure exceptions. A broader
metadata run earlier in this slice encountered unrelated shared-tree failures:
three Pillow dependency expectation failures and ADR-162 exceeding its 300-line
bound (304 lines). Those files were not repaired here; the relevant ADR and
package-boundary checks above passed. An early new test used the wrong DTO field
(`law` instead of `mode`); it was corrected and the complete nine-test settlement
module passed afterward.

Remaining limits: the four historical live unknown queries lack sufficient
completion/focus evidence and are not reclassified or cleared. Opaque
authority-local/connection-backed effects, uncertain child calls and lost replies
retain their existing uncertainty contract. Retiring an old release/scope does
not implicitly resolve its incidents. Reindex promotion proves index recovery,
not every query or unrelated plugin's recovery; an owner must provide the exact
corresponding evidence. No background query probe, arbitrary plugin repair API,
generic dependency scanner, paid model call, exhaustive suite, release artifact
or compatibility repin was introduced. The actual-plugin rehearsal did not inject
a lost embedding reply because this indexed-focus route makes no embedding call;
uncertain-child preservation is covered by focused custody/settlement tests.

## 2026-09-25 — Interactive semantic preview lifetime

R&D scope: the bottom-right preview in the full spatial view. Two concrete
presentation defects explained the report: the workspace ignored satellite
hover exit in full spatial mode, and the inspector had `pointer-events: none`.
Its feedback buttons were visible but could not receive pointer input. Rebuilding
the entire inspector on each update also replaced its controls and focus.

The workspace now clears hover normally. A presentation-owned inspector follows
the current hovered or selected particle, allows a 200ms pointer handoff to the
panel, and retains it while the pointer or keyboard focus is inside. It hides
immediately for removed/stale targets or when leaving spatial mode. A shared
UIKit close icon and Escape dismiss it; an unchanged selected snapshot does not
reopen it. Same-target updates preserve the feedback controls and their pending
save. The panel accepts pointer input, text selection, and bounded scrolling.

| Scenario | Expected and observed after fix | Regression/evidence |
| --- | --- | --- |
| Enter spatial with no active particle; hover then leave | Hidden initially; preview disappears after the handoff window | Existing workspace scenario failed before the fix (`hidden` was false); now passes |
| Move from a particle into its preview, then leave | Panel remains usable during pointer/focus interaction and hides afterward | New inspector interaction tests; disposable real-browser handoff and settled hidden-state check |
| Save feedback while the same projection refreshes | One save, stable controls, eventual selected feedback state | New pending-save/focus regression; real WebGPU fixture with delayed synthetic save and snapshot refresh |
| Thumbs, strength, Clear | Controls receive input above the renderer | Browser verified negative feedback, Strong strength, clear, and positive feedback: four synthetic saves completed |
| Close or Escape; refresh; interact with another target | Closed preview stays dismissed for the same selection; another target opens normally; keyboard focus returns to spatial mode control | New regression and browser checks |
| Remove target, invalidate projection, exit spatial, dispose | No retained stale preview or dangling hide timer | New adversarial/disposal tests |

Exact commands from the repository root:

```sh
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/spatialNavigation.interaction.test.ts -t 'routes a full-spatial brane'
# Before fix: failed because hover exit left the inspector visible.
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/spatialNavigation.interaction.test.ts src/modules/spatial/workspace/spatial.css.test.ts
# After fix: 36 passed, 5.05s.
npm --prefix shell/web run test:interaction -- src/modules/spatial/presentation/inspector.interaction.test.ts
# 8 passed, 1.21s.
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/semanticCards.interaction.test.ts src/modules/spatial/records/feedbackControls.interaction.test.ts src/modules/spatial/records/domainRecordSpatial.integration.test.ts
# 16 passed, 2.07s; jsdom emitted its existing scrollTo-not-implemented notice.
npm --prefix shell/web run typecheck
# Passed.
python3 -B /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/modules/spatial/presentation --json
# Compliant: 11 entries, largest source 585 lines, no exceptions.
python3 -B /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/modules/spatial/workspace --json
# Compliant: 14 entries, largest source 940 lines, no exceptions.
git diff --check -- shell/web/src/modules/spatial/presentation shell/web/src/modules/spatial/workspace docs/development/reliability-scenario-ledger.md
# Passed.
```

Disposable integrated presentation rehearsal:
`node /private/tmp/branespace-particle-feedback-20260925/server.mjs`, isolated
port 5373, `preview.html` in that scratch directory. It composed the actual
Chrome, Cards, feedback controls and WebGPU renderer with synthetic particles
and local delayed feedback operations. The test tab was closed and the owned
server exited 0. No live home, Core, registry, permission, model call or user
service was changed. Web Shell refresh loads the change.

This is focused presentation evidence, not backend/plugin or release
qualification. Physical touch devices and exhaustive suites were not exercised.
The previously recorded WebGPU topology-guide warning remains outside this
slice; no renderer warning was suppressed as part of this fix.

## User-requested fresh development reset — 2026-09-25, 19:02 UTC

R&D operations only. The user explicitly authorized a fresh environment for
onboarding. Pre/post `bash tools/development/stop-dev-services.sh --dry-run
--ports 8774,5173,5179` found no development service processes. The guarded
`/private/tmp/branespace-reset-latest-20260925.py` archived the existing dev home,
local Registry state and Shell Vite cache (three existing targets) under
`/Users/ivansivak/Branespace-reset-archives/20260925T190231.206801Z`, with an exact
manifest and private permissions. Previous archives, source changes, dependencies
and installed models were preserved.

Standard `branespace init --home /Users/ivansivak/.branespace-dev` passed with
76 migrations. Standard `WRANGLER_SEND_METRICS=false CI=1 npm run
registry:db:prepare:local` in the web monorepo applied four local migrations.
`branespace doctor` and `branespace onboarding status`, with all three documented
source roots, passed: healthy; 31 valid discovered manifests; zero installed,
enabled, activated or runtime-loaded plugins and active grants; `needs_setup`;
no default inference/embedding presets or provider connections. Home mode is
0700. Browser storage was left unchanged; use the new Core trusted launch URL
in a fresh tab. No servers or model calls were started; onboarding is left to
the user. No product tests or release gates were needed for this data reset.
Safe result metadata: `/private/tmp/branespace-reset-latest-20260925-result.json`.


## 2026-09-25 — Fresh onboarding rejects inert Conversations channel contracts

R&D scope: final onboarding apply after the user's fresh environment reset.
Read-only live inspection found `kernel.plugin.activation.failed` event 25 at
`2026-09-25T19:23:24.696Z`: `ai.branespace.core.conversations` version `0.2.4`,
`activation_manifest_invalid`, `entrypoints must not be empty.` Provider
connections were saved, but foundation activation stopped before model defaults
were saved. This is a concrete validator incompatibility with the recently added
inert `channel.inspect.v1`, `channel.receive_text.v1` and `channel.send_text.v1`
contract definitions, rather than evidence of a provider or permission failure.

The generic semantic-source admission predicate incorrectly excluded capability
contract definitions. Removing only that exclusion admits the existing inert
source under ADR-117/156 while retaining every executable/effect exclusion. No
plugin ID special case, dummy runtime, model allowlist, plugin release change,
permission grant or settings rebinding was added. ADR-156 and the decision
register clarify the existing inert composition rule. Pure contract stewards
without semantic-source declarations remain source-only. Activation failures now
supply the exact plugin review target, and the Shell explains invalid manifests
without exposing raw diagnostics.

| Scenario | Expected / observed | Coverage |
| --- | --- | --- |
| Existing Conversations manifest with inert channel packages | Activates without an entrypoint or executable provider | Two positive regressions first reproduced the old rejection; current real manifest passes |
| Generic inert semantic source plus contract package | Package validated and included in exact manifest identity | Synthetic package admission, invalid package and digest regressions |
| Runtime/effect declarations or pure contract steward | Existing entrypoint/source-only restrictions retained | Negative admission matrix and focused contract-steward architecture test |
| Activation failure during onboarding | Exact failure code and affected plugin available for review | Backend command test and Shell safe-error projection test |
| Fresh HTTP onboarding, restart, repeated apply | Ready runtime, defaults and bound Memory configuration survive restart; repeated setup succeeds | Disposable actual-plugin HTTP rehearsal below |

Exact verification commands and results:

```sh
.venv/bin/python -m unittest tests.contract.extensions.catalogs.manifests.test_plugin_relevance_manifest tests.contract.extensions.catalogs.manifests.test_plugin_manifests tests.integration.capabilities.contracts.test_capability_contract_manifest -q
# 63 passed, 0.027s.
.venv/bin/python -m unittest tests.unit.app.services.onboarding.test_commands -q
# 13 passed, 0.004s. An initial new fixture argument was corrected before this run.
npm --prefix shell/web run test:interaction -- src/bridge/onboarding/onboardingClient.test.ts
# 16 passed, 476ms total.
.venv/bin/python -m unittest tests.integration.onboarding.test_first_run_runtime_expansion.FirstRunRuntimeExpansionTests.test_blank_http_node_prepares_ollama_and_discovers_models_without_restart -q
# 1 passed, 20.199s. Initial sandbox attempt denied the ephemeral loopback bind;
# rerun with sandbox permission completed and cleaned up its server and home.
.venv/bin/python -m unittest tests.architecture.capabilities.test_adr121_capability_contract_packages.ADR121CapabilityContractPackageTests.test_contract_stewards_remain_non_activatable_source_data tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata -q
# 5 passed, 0.123s.
.venv/bin/ruff check branespace/kernel/domain/extensions/_plugin_manifest_shape.py branespace/app/services/onboarding/commands.py tests/contract/extensions/catalogs/manifests/test_plugin_relevance_manifest.py tests/unit/app/services/onboarding/test_commands.py
.venv/bin/ruff format --check branespace/kernel/domain/extensions/_plugin_manifest_shape.py branespace/app/services/onboarding/commands.py tests/contract/extensions/catalogs/manifests/test_plugin_relevance_manifest.py tests/unit/app/services/onboarding/test_commands.py
# Both passed; four files already formatted.
```

Structure checks using the elite skill's `check_repository_structure.py --root
<path> --json` passed for kernel/domain/extensions, the manifest contract tests,
app/services/onboarding, unit onboarding tests and shell/web/src/bridge/onboarding.
Scoped final `git diff --check` passed. Other tasks' shared-tree edits were preserved.

The HTTP rehearsal used actual current Conversations, Ollama, Agentic Engine,
Memory, Computer and Local Vector plugin sources, a temporary home and an
isolated loopback model-metadata fixture. It exercises normal provider prepare,
model discovery, final apply, restart and repeated apply through FastAPI. It
makes no model inference calls and is not a live OpenAI/Ollama compatibility
qualification or a browser click-through. No exhaustive suite, release build,
compatibility repin or paid call was run. The user's home, running services,
permissions and active releases were not changed. Restarting the user's Core
loads the validator correction; onboarding can then be retried without another
environment reset. Live recovery remains for the user's retest.


## 2026-09-25 — Contract stewards offered an impossible activation workflow

R&D scope: Core Explicit Tools appeared to require a repaired release because
its activation preflight reported `entrypoints must not be empty.` Read-only
inspection of the user's current home confirmed `ai.branespace.core.tools`
`0.1.2` was installed and enabled, not activated or runtime-loaded, with no
recorded activation failure. The visible error was the preflight projection.
The actual manifest contains five inert capability packages and no provider,
requirement or executable entrypoint. ADR-117 deliberately keeps such contract
stewards source-only; unlike the preceding Conversations defect, admitting
activation would be the wrong correction.

The source catalog now positively identifies validated inert contract stewards
and exposes a `source_only` presentation fact through the existing HTTP list.
Classification requires actual contract definitions, no executable/effect or
capability-consumer declarations, and only known inert metadata. New manifest
fields default to unclassified. Semantic sources, records, views, connections
and skills retain their separate activation paths. Missing/conflicting sources,
current activations and older still-loaded runtimes never receive this flag.
No plugin identity list, lifecycle/admission change or authority grant was added.

The Web Shell strictly validates this optional fact (absent means false), shows
neutral contract-reference guidance and omits install/enable/activate/reload
prompts for that class. Already-enabled entries retain explicit Disable. Health
preserves the actual blocked entry/count and explains that disabling the
unnecessary lifecycle entry clears its check. Existing validation diagnostics
and durable failure evidence remain; executable-plugin repair messages remain
available. No live cleanup, activation or service restart was performed.

| Scenario | Expected / observed | Evidence |
| --- | --- | --- |
| Actual Tools and Models manifests discovered | Shared definitions identified without activation | New HTTP regression initially failed because the classification was absent; now passes |
| Actual Conversations manifest also discovered | Its independent activation-only semantic role remains available | Same actual-source HTTP regression |
| Install, enable and failed activation through normal HTTP, then restart | Inert source remains identified; no executable runtime admitted | Disposable lifecycle rehearsal uses actual command composition and exact identity requests |
| Explicit Disable after restart | Entry disabled; source definitions still discoverable | Same HTTP rehearsal |
| Duplicate/missing source, or older loaded runtime | Cannot claim verified source-only state | Adversarial HTTP/catalog assertions |
| Runtime artifact, entrypoint, migration, stream, provided/required capability | Cannot be disguised as inert contract stewardship | Focused manifest classification matrix |
| Plugin details and Health with an enabled contract reference | Disable available, no Activate or false publisher-repair instruction; actual blocker preserved | DOM interaction tests and strict bridge regression |
| Absent, malformed or contradictory source-only field | Old responses default false; nonboolean/discovery/activation/runtime contradictions rejected | Bridge tests |

Verification commands from the repository root:

```sh
.venv/bin/python -m unittest tests.integration.capabilities.contracts.test_capability_contract_manifest tests.integration.capabilities.contracts.test_source_contract_presentation -q
# 18 passed, 14.157s, after the initial red actual-source HTTP regression.
.venv/bin/python -m unittest tests.integration.extensions.lifecycle.test_http_plugins.HttpPluginSurfaceTests.test_plugins_endpoint_projects_source_and_durable_lifecycle_state tests.integration.extensions.lifecycle.test_http_plugins.HttpPluginSurfaceTests.test_plugins_endpoint_reports_runtime_loaded_from_server_snapshot tests.integration.capabilities.contracts.test_source_contract_presentation tests.integration.capabilities.contracts.test_capability_contract_manifest tests.contract.extensions.catalogs.manifests.test_plugin_relevance_manifest -q
# 38 passed; two older HTTP expectations failed on existing managed-source-root,
# publisher-prose and runtime-reconciliation additions. Their fixtures were updated
# to the current response, including the new source_only field.
.venv/bin/python -m unittest tests.integration.extensions.lifecycle.test_http_plugins.HttpPluginSurfaceTests.test_plugins_endpoint_projects_source_and_durable_lifecycle_state tests.integration.extensions.lifecycle.test_http_plugins.HttpPluginSurfaceTests.test_plugins_endpoint_reports_runtime_loaded_from_server_snapshot -q
# Both corrected HTTP cases passed, 27.643s; the 40 selected cases now pass across these runs.
.venv/bin/python -m unittest tests.architecture.capabilities.test_adr121_capability_contract_packages.ADR121CapabilityContractPackageTests.test_contract_stewards_remain_non_activatable_source_data tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_plugin_services_perform_no_filesystem_or_json_loading tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_http_surface_does_not_import_concrete_layers -q
# 4 passed, 0.544s.
npm --prefix shell/web run test:interaction -- src/bridge/plugins/pluginSystemClient.test.ts src/host/system/composition/SystemPluginRecovery.interaction.test.tsx src/host/system/status/SystemHealthPanel.interaction.test.tsx src/host/system/plugins/SystemPluginsPanel.interaction.test.tsx
# 94 passed, 2.19s. Existing jsdom scrollTo-not-implemented notices remain.
npm --prefix shell/web run typecheck
# Passed, including the final bridge coherence changes.
```

Ruff check and format check passed for the nine touched Python source/test files;
scoped `git diff --check` passed. The skill structure checker passed for the
changed kernel plugin services, lifecycle application services, HTTP plugin
surface/composition, both backend test directories and the affected Shell
scopes. The lifecycle HTTP fixture file remains below 1,000 lines; no directory
limit was relaxed. The review additionally guarded against replacing evidence
of a mounted executable with a newer inert-source classification.

All homes were temporary and removed by the tests. HTTP rehearsal used the real
Core Tools/Models/Conversations manifests and ordinary install/enable/activate/
disable endpoints; transport authentication used the existing test verifier.
No model call, live permission, release replacement, exhaustive suite or artifact
build occurred. Browser click-through was not run; rendered behavior is covered
by DOM interaction tests. This is focused R&D evidence, not release qualification.
The user must restart Core to expose the new catalog fact and refresh Settings;
then their already-enabled Tools entry can be explicitly disabled. Its source
contracts remain available. Empty source placeholders without contract packages
are outside this deliberately positive contract-steward classification.

## 2026-09-25 — False unavailable label for current Agent profiles

R&D scope: the composer displayed `This saved autonomous profile is currently
unavailable.` despite a usable saved Agent profile. Read-only inspection through
the data-layer preset store confirmed the user's default was an active
function-tool profile with OpenAI `gpt-6-sol`; no live configuration was changed.

The function-tool list projection deliberately returns `indeterminate` for
nondeleted profiles because listing intent does not establish per-run readiness.
The Shell already respected this distinction for the profile menu badge and
repair panel, but the composer description independently treated every state
other than `available` as unavailable. Removing a neutral explanatory description
elsewhere exposed its generic error fallback. Three new interaction scenarios
reproduced the exact sentence before the correction.

The three presentation sites now use the same private predicate. Only the
existing function-tool `indeterminate` exemption applies; no availability state,
permission, admission check or saved binding is altered.

| Scenario | Expected / observed | Evidence |
| --- | --- | --- |
| Initial current Agent selection while permission inspection is pending, then resolved | No false unavailable label or repair panel; independent permission read continues | New interaction regression |
| Actual unavailable function-tool binding | Warning and unavailable badge remain; no permission read for that selection | New recovery regression preconditions |
| Refresh repairs listing, or user selects an indeterminate tool profile | Previous unavailable label clears, draft remains, no grant or submission occurs | Two new interaction regressions |
| Sequential profile unavailable or indeterminate | Existing diagnostic remains; no substitute model/profile selected | Parameterized existing regression |
| Current browser after Vite source update | Selected default still shows OpenAI model label; composer description is empty | Read-only rendered DOM inspection; no click, reload, save or model call |

Exact verification (repository root unless specified):

```sh
# From shell/web, before the production correction:
npm run test:interaction -- src/modules/agentic/profiles/catalog.interaction.test.ts
# 3 expected failures reproduced the exact label; 14 passed.
# From shell/web, after the correction:
npm run test:interaction -- src/modules/agentic/profiles/catalog.interaction.test.ts src/modules/agentic/profiles/selection.interaction.test.ts src/modules/agentic/profiles/loading.interaction.test.ts src/modules/agentic/functionTools/sendReadiness.interaction.test.ts
# 45 passed.
npm run typecheck
# Passed.
# From the repository root:
.venv/bin/python tools/repository/architecture_guard.py --check
# Passed, with 345 existing repository warnings; no broad remediation attempted.
.venv/bin/python /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/modules/agentic/profiles --json
# Compliant: 11 immediate entries, maximum 755 physical source lines, no violations.
git diff --check -- shell/web/src/modules/agentic/profiles/catalog.ts shell/web/src/modules/agentic/profiles/catalog.interaction.test.ts docs/development/reliability-scenario-ledger.md
# Passed.
```

Focused review confirmed real unavailability is still presented and request,
authorization and submission paths are unchanged. No Core restart, profile
repair, authorization renewal or environment reset is required for this label
correction. Live inspection was read-only; no server was started or stopped.
Full suites, a new integrated Core rehearsal and release qualification were not
run for this bounded presentation-only change. The observed browser result does
not by itself establish that a subsequent model/tool execution will succeed;
those existing readiness checks remain authoritative.


## 2026-09-25 — Function-tool start fails during another conversation’s approval

R&D scope: a new conversation reported `function_tool_initial_unavailable` and
instructed the user to review permissions. Read-only inspection of its durable
turn found acceptance, dispatch and context-selection events, followed by failure
before any Job/Run binding. Another turn using the same saved profile revision
was running and reached a prepared tool-operation approval during that interval.
The normal Profile details permission review reported **all 12 permissions
allowed**. No live grants, saved configuration or running services were changed.

The live failure did not retain an exception, so its exact historical stack is
not recoverable. A first disposable two-conversation HTTP probe reproduced the
same no-Run start failure; instrumented repetitions did not. Investigation then
found a concrete lock inversion: initial Run consumption takes the plugin
callback gate before the SQLite writer; pending tool approval refresh took the
writer before currentness could request the callback gate. A deterministic
barrier at the real pending-review path reproduced `database is locked` without
random timing. The initial-consumption catch can turn that precommit failure into
precisely the observed unavailable result. This establishes a matching defect,
without pretending the old turn contains evidence that was never recorded.

The correction applies the existing `runtime_currentness_transaction` ordering
to callback-bearing function-tool approval, journal, model admission and delivery
transactions. Pure record settlement remains with its existing transaction
owner. The host callback delivery window also takes the callback gate before its
cancellation lock, matching cancellation’s existing order. Provider dispatch,
network calls and waiting for operator approval remain outside these gates.
No permission, exact binding, outcome-unknown or effect-retry rule is changed.

Failed start diagnostics now retain a bounded set of Core source locations and
local turn/challenge identifiers, including the previously swallowed
initialization failure. Exception prose, provider paths, locals, model content
and credentials are excluded; logging cannot alter terminalization. The generic
backend reason no longer implies a permission failure. Historical Shell notices
get honest wording and a **Review profile** button targeting the failed attempt’s
exact saved profile revision. Navigation neither grants access nor resubmits the
message, and preserves the composer’s independently selected profile and draft.

| Scenario | Expected / observed | Evidence |
| --- | --- | --- |
| Fully authorized new turn while another same-profile turn waits for tool approval | Both can make progress; no writer/callback lock cycle | Initial HTTP probe failed once; deterministic pending-review regression red, then green |
| Callback-bearing journal admission during another callback’s write | Same ordering throughout adjacent tool paths | Focused adjacent regression and source-boundary check |
| Permission revoked after preparation | Invocation remains denied | Existing focused revocation regression |
| Lost approval/readback or uncertain commit | Uncertainty retained; no repeat effect | Existing readback and transaction regressions |
| Precommit initialization exception | Unavailable once; safe location diagnostic; no content or retry | New initialization regression and 3 diagnostic tests |
| Historical failed turn after changing composer selection | Review opens failed turn’s exact profile; draft and current selection preserved | Shell interaction regression |
| User’s existing browser | Correct new notice and Review profile action; returns to same one-exchange conversation | Actual GUI navigation, no submission or profile save |

Exact verification (repository root unless specified):

```sh
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.submissions.test_context_currentness tests.integration.agents.function_tool_preparation.initial_consent.test_implicit_initial_owner.FunctionToolImplicitWebInitialOwnerTests.test_exact_accepted_web_turn_initializes_once_without_approving_any_operation -v
# 3 passed, 44.533s (rerun with permission for disposable loopback fixture).
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.coordinators.test_web_memory.FunctionToolWebMemoryHttpTests.test_bound_memory_and_three_tools_complete_without_structural_amplification -v
# 1 passed, 21.898s; initial isolated baseline.
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.coordinators.test_web_memory.FunctionToolWebMemoryHttpTests.test_pending_tool_review_keeps_writer_free_while_waiting_for_callback_gate tests.integration.extensions.runtime_core.test_transaction_currentness -v
# 6 passed, 67.605s; new deterministic regression failed before correction.
.venv/bin/python -m unittest tests.unit.app.services.agent_sessions.test_function_tool_start_diagnostics tests.integration.agents.runs.sequential.execution.test_session_initialization -q
# 14 passed, 139.279s.
# From shell/web:
npm run test:interaction -- src/modules/agentic/sessions/messageActions.interaction.test.ts src/modules/agentic/workspace/feedback.test.ts src/modules/agentic/turns/receiptRecovery.interaction.test.ts src/modules/agentic/functionTools/sendReadiness.interaction.test.ts src/host/system/profiles/functionTools/FunctionToolProfileDetailsNavigation.interaction.test.tsx
# 72 passed; jsdom Window.scrollTo notices.
npm run typecheck
# Passed.
# From repository root:
.venv/bin/python tools/repository/architecture_guard.py --check
# Passed: 345 repository warnings; no broad cleanup attempted.
```

The existing lock-order fixture required an explicit short timeout on its
contending connection: changing a module constant no longer changes the bound
connection function’s default parameter. The revised fixture still creates the
same forced conflict and checks the real database write, rather than increasing
timeouts to hide it.

Additional focused approval checks and the concurrent HTTP probe:

```sh
.venv/bin/python -m unittest tests.integration.agents.function_tool_approval.review.test_remote_review.RemoteToolOperationReviewTests.test_leaf_revocation_invalidates_pending_review_but_preserves_model_continuation tests.integration.agents.function_tool_approval.review.test_remote_review.RemoteToolOperationReviewTests.test_lost_approved_readback_cannot_publish_consent_or_retry -v
# 2 passed, 31.290s.
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python /tmp/branespace_concurrent_function_tool_probe.py
# 1 passed, 24.663s after correction.
```

The probe’s second Run deliberately throws a synthetic execution sentinel after
binding; its resulting `outcome_unknown` is expected fixture evidence, not a
claim that both synthetic Runs completed. The first Run completes. This probe
verifies the previously failing second-start boundary with Memory, native roles
and three MCP tool bindings while preserving uncertain execution semantics.

Parent-owned diagnostics/presentation structure checks passed with the skill’s
default policy for these exact roots: `runs/sequential/preparation/session`,
`runs/function_tools/preparation`, `sessions/runtime` under
`branespace/app/services/agents`; `tests/unit/app/services/agent_sessions`;
`tests/integration/agents/runs/sequential/execution`; and `sessions`, `workspace`
under `shell/web/src/modules/agentic`. Only generated Python `__pycache__`
metadata was excluded. The command form was:

```sh
.venv/bin/python /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root <exact-root-above> --json
```

Adjacent lock-order verification:

```sh
.venv/bin/python -m unittest -q \
  tests.integration.agents.function_tools.execution.test_callback_lock_order \
  tests.integration.agents.function_tools.execution.test_session_authority \
  tests.integration.agents.function_tools.admission.test_invocation_journal.ToolInvocationJournalTests.test_reservation_consumption_fence_and_known_success_are_atomic_and_content_free \
  tests.integration.agents.function_tools.admission.test_invocation_journal.ToolInvocationJournalTests.test_invalid_or_lost_settlement_rolls_back_completion_and_preserves_dispatch \
  tests.integration.agents.function_tools.execution.test_model_moves.FunctionToolModelMoveTests.test_lost_terminal_ack_never_releases_or_replays_known_response \
  tests.integration.agents.function_tools.execution.test_worker_custody_protocol.FunctionToolWorkerCustodyProtocolTests.test_real_worker_finishes_after_pre_move_refusal_without_a_result_handle
# 12 passed, 109.211s.
```

The new journal interleaving also failed deterministically with the former
writer-first helper substituted (`OperationalError: database is locked`), then
passed with the correction. Additional method-scoped AST assertions prevent
reintroduction at the specifically audited callback-bearing boundaries; they do
not claim dynamic concurrency coverage for every method. Structure checks also
passed `tools/execution`, `runs/function_tools/execution`, `sessions/context`
under the application Agent services and
`tests/integration/agents/function_tools/execution` (9/12/8/10 immediate files).
Ruff and scoped diff checks passed for these changed files.

Independent review confirmed that no new gate encloses provider execution,
network effects or operator waits. Delivery’s gate includes settled-response
materialization and local currentness/rejection writes, followed by an IPC
enqueue bounded to two seconds; the bound applies to enqueue, not to the entire
currentness inspection. The separate private runtime callback mechanism and
model/network concurrency remain unchanged.

The subsequent real-plugin rehearsal exposed a second, independent admission
race. Two simultaneous HTTP submissions used the same home/authority/resource
tuple. The first initial challenge reached `APPROVED`; the competing preparation
observed `APPROVED_EXISTS` before that first challenge was consumed, and refused
the second turn before Run binding. Ordered overlap (start the second conversation
while the first model call is still blocked) succeeded, distinguishing this brief
admission race from serialization of model execution.

The correction holds the existing per-resource transition guard across initial
preparation and immediate per-operation consumption. Web and the adjacent remote
channel consumer use the same helper. The guard exits before execution or a human
initial-approval wait. Existing challenge identities, durable state transitions,
exact compare-and-swap, expiry, grants and the one-active explicit challenge rule
are unchanged. No automatic retry, new lock namespace or global execution gate
was introduced.

| Additional scenario | Expected / observed | Evidence |
| --- | --- | --- |
| Simultaneous automatic initial admission on one resource tuple | Each challenge consumes before the competing preparation proceeds; distinct Runs bind | Deterministic forced-`APPROVED` collision failed before correction, then passed |
| Cancelled turn or exception during initial preparation | Guard and owner custody release; no Run execution | Focused lifecycle regression |
| Human initial approval required | Transition guard released before waiting | Focused lifecycle regression |
| Remote channel's immediate initial admission | Same transition ordering; execution outside guard; duplicate input does not replay | Existing real host/worker test strengthened with boundary assertions |

The remote host regression failed before its callsite correction and then passed
with the existing run-start checks:

```sh
.venv/bin/python -m unittest tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_phone_message_uses_locally_reviewed_grants_and_returns_canonical_reply_once tests.integration.governance.channels.test_run_start -q
# 3 passed, 44.201s.
```

Initial-admission verification:

```sh
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.initial_consent.test_implicit_initial_owner.FunctionToolConcurrentInitialAdmissionTests -v
# Before adding its lifecycle test: 1 deterministic overlap test failed before
# correction (16.083s), then passed after correction (16.151s).
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.initial_consent.test_implicit_initial_owner -v
# 8 tests, 185.023s: 6 passed; 2 test-fixture issues below were corrected.
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.initial_consent.test_implicit_initial_owner.FunctionToolConcurrentInitialAdmissionTests.test_initial_window_releases_on_cancellation_error_and_before_human_wait -v
# 1 passed, 16.359s.
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.initial_consent.test_implicit_initial_owner.FunctionToolImplicitWebInitialOwnerTests.test_profile_or_presenter_changes_after_eligibility_cannot_approve_the_challenge -v
# 1 passed, 30.997s.
```

The new cancellation fixture initially treated the projected state string as an
enum; its assertion and explicit cleanup observation were corrected. The existing
profile-drift fixture mocked a store reread no longer used by currentness checks.
It now invalidates the actual prepared-configuration lease, retaining the
assertions that initialization is never called and no events, Jobs or effects
are added. It first proves that the public profile writer refuses an in-use
revision. No production permission/currentness check was loosened. All eight
behaviors passed across the module run and the two targeted reruns; the full
module was not repeated after these test-only corrections.

Independent final review found no callback-gate-to-resource-transition inverse
in the audited production callers. Web exits the transition before human waits,
execution and outer owner cleanup, including cancellation returns and exceptions.
Remote execution, publishing and cleanup likewise occur after release. Existing
reentrant preparation-failure cleanup, initialized custody transfer and exact
challenge compare-and-swap remain intact.

Structure checks also passed `branespace/app/services/governance/remote_channels`,
`tests/integration/governance/channels` and
`tests/integration/agents/function_tool_preparation/initial_consent` with the
default policy (11/11/9 immediate files). Rechecked preparation and session runtime
scopes remain compliant. Ruff passed for the admission helper, both consumers and
their changed tests.

The final disposable integrated rehearsal passed once through the normal HTTP
onboarding, plugin inventory, composition/profile, grant and presenter paths.
Activated/runtime-loaded inventory included the actual Agentic Engine 0.3.25,
Ollama 0.1.17, local macOS computer 0.3.1 and Memory 0.2.4 plugins. The tested
function-tool profile deliberately selected no tools and disabled Memory; a
deterministic loopback Ollama protocol fixture supplied a model identity supported
by the current provider. No external model or paid call was made.

```sh
/usr/bin/time -p .venv/bin/python /private/tmp/branespace-function-starts-20260925/final_simultaneous.py > /private/tmp/branespace-function-starts-20260925/final-simultaneous.log 2>&1
# Exit 0, 25.00s. Two simultaneous starts, two distinct completed Runs.
```

Both model requests had to reach a barrier before either could return, proving
overlap (arrival gap 1.33s). There were exactly two `/api/chat` requests, no
`/api/embed`, and both terminal receipts reported zero tool attempts and zero
unsuccessful attempts. The fresh home was
`/private/tmp/branespace-function-starts-20260925/attempt-s69sgo1i`; final evidence
is in `final-simultaneous.log` beside the script. Process 15627 exited, the fixture
thread joined and port 51800 had no remaining listener. Earlier failed
simultaneous traces (`run-2.log`, `run-3.log`) and the passing ordered-overlap trace
remain in that directory. The failed attempts' single dispatched model request
timed out at the deliberately unreleased fixture barrier after the other start
was refused; their `outcome_unknown` preserves that fixture-induced uncertainty.

The final architecture guard passed (4,568 source files, 986 Git-owned directories,
708 legacy Python packages, 345 warnings). Scoped diff checks passed. This is
focused concurrency and recovery evidence, not exhaustive load testing or release
qualification. The integrated model fixture does not establish compatibility
with every model, selected tool combination or Memory profile. No live home or
running user service was modified, and no approval was granted in the user's
browser. Loading the backend correction requires the user's next Core restart;
the failed message is not resubmitted automatically.

## 2026-09-26 — Cloudflare MCP connection recovery after an exact binding change

R&D investigation of the reported conversation refusal, Profile permission review
failure and Connections catalog-review dead end. These are two distinct temporal
observations, not evidence that one cause explains every message.

Read-only inspection through existing SQLite adapters and the Web Shell found:

- The first API Spec Search completed at 21:34:52 UTC on September 25. The next
  Code Executor operation was explicitly approved at 21:35:41.957, invalidated at
  21:35:47.710, and rejected before reservation/dispatch at 21:35:48.307. The
  generic `authorization_required` reason does not prove a missing user grant.
- OAuth refresh had succeeded at 21:33:12.676. The new credential expired at
  22:33:12.676, and the relevant equivalent catalog observation expired at
  21:38:16.174. Neither wall-clock expiry explains that refusal. Read-only
  canonical recipient checks also passed. No historical source-location
  diagnostic was recorded at the credential-preparation catch.
- At 21:44:45.463, a connection edit changed only its display name. The current
  connection event revision became 1098; its saved MCP gateway choice and
  consumed OAuth approval still covered revision 697. This later exact binding
  mismatch explains the current recovery screens, not the preceding operation
  refusal. Existing contracts bind these reviews to the whole connection
  revision, including this metadata edit.
- The Shell presented the stored OAuth lifecycle as “Signed in”, skipped saving
  the same gateway when the user pressed Next, and reduced the currentness
  refusals to generic errors. Thus normal navigation did not expose the explicit
  reviews required by the owner-defined contracts.

Selected nonsecret metadata is preserved at
`/private/tmp/branespace-cloudflare-recovery-20260925/live-metadata.json`.
No live home, grant, credential, account sign-in or service was changed during
inspection. Tool arguments and private provider responses are not evidence
artifacts.

| Bounded scenario | Expected behavior | Result / regression evidence |
| --- | --- | --- |
| Rename a saved connection, then review catalog access | Identify the stale exact gateway choice; require an explicit current selection | Reproduced generic 503 before correction; focused HTTP regression now expects closed 409 `remote_client_selection_required` |
| Confirm the current gateway after the same rename | Identify the consumed OAuth approval's stale parent; expose explicit fresh sign-in | Actual OAuth fixture reproduced generic unavailable before correction; now returns closed 409 `remote_oauth_reauthorization_required` |
| Change the active source revision | Require the same exact parent review, without silently rebinding existing consent | Actual OAuth fixture covers source revision drift independently of connection revision drift |
| Missing/disabled parent, unresolved credential, arbitrary internal failure | Preserve generic unavailable; do not claim sign-in will repair unrelated failures | Typed recovery classification is restricted to proven active-parent revision drift |
| Renew sign-in while retaining the authorization ID | Clear Shell recovery only after a ready, new authorization generation | Focused Shell regression distinguishes authorization generation from credential/lease refresh |
| Recover tool setup and review Profile permissions | Keep ordinary explicit gateway, OAuth, catalog and Profile authority steps; no automatic grant or Run replay | Disposable actual-plugin rehearsal and focused Shell verification recorded below |

The application composition translates precise owner failures to closed HTTP
codes; the Shell presents recovery navigation. No plugin identity or Cloudflare
behavior is hard-coded into Core. Exact authority, uncertain-effect handling,
and permission ownership are unchanged.

Focused backend recovery verification:

```sh
.venv/bin/python -m unittest tests.integration.extensions.mcp_gateway.commands.test_http_catalog_grants tests.integration.extensions.authorization.catalog.test_oauth_mcp.OAuthMcpCatalogTests.test_connection_rename_requires_new_oauth_review_after_explicit_gateway_reselection tests.integration.extensions.authorization.catalog.test_oauth_mcp.OAuthMcpCatalogTests.test_source_change_requires_new_oauth_review_after_explicit_gateway_reselection -q
# 9 passed, 32.425s. Rename and source-drift regressions failed before correction.
```

The complete disposable recovery sequence then passed through real application
HTTP interfaces and normal install, enable and activate operations for the current
supported OAuth (`core.connections` 0.1.2), MCP Connections (`integration.mcp`
0.1.0) and MCP Gateway (`provider.mcp` 0.1.4) plugins. The catalog caller 0.1.0
was also activated; Core Explicit Tools 0.1.2 was discovered as source-only.

```sh
/usr/bin/time -p .venv/bin/python /private/tmp/branespace-mcp-rename-20260926/rehearse.py > /private/tmp/branespace-mcp-rename-20260926/run-2.log 2>&1
# Exit 0, 23.18s; cleanups_ok=true.
```

The normal authenticated HTTP flow established gateway revision 1, explicitly
reviewed client registration, completed the signed two-phase OAuth ceremony and
callback, and authorized/discovered the initial catalog. After the rename, review
returned the first precise 409 without writes or effects. Explicitly confirming
gateway revision 2 exposed the second precise 409, also without writes or
effects. The fresh setup reused the registered client but required a fresh
explicit registration selection and sign-in. Its authorization ID stayed the
same while its authorization generation advanced from 1 to 2. Fresh catalog
authority was initially missing, was explicitly granted, and produced a distinct
successful catalog observation. Counts were one registration, two token
exchanges, two `tools/list` calls and zero tool effects.

The fresh home is
`/private/tmp/branespace-mcp-rename-20260926/attempt-clc5okd3`. The script and log
are retained beside it. HTTP used TestClient, the actual gateway used a loopback
MCP fixture, and external OAuth protocol responses, vault and browser launch were
synthetic. This establishes the application/plugin recovery sequence without
claiming a fresh Cloudflare account sign-in or browser-rendered walkthrough. The
Python process exited, all cleanup callbacks passed and its ephemeral loopback
server closed; no user service was restarted. New Profile binding/grant review
after renewed OAuth remains explicit and does not replay the rejected operation.

Shell recovery verification (working directory `shell/web`):

```sh
npm run test:interaction -- src/bridge/connections/remoteToolClient.test.ts src/bridge/functionTools/profiles/functionToolCatalogReadiness.test.ts src/host/system/connections/RemoteToolSetup.interaction.test.tsx src/host/system/connections/OAuthConnectionSetup.interaction.test.tsx src/host/permissions/FunctionToolGrantPanel.interaction.test.tsx
# 5 files, 110 tests passed, 4.21s.
npm run typecheck
# Passed.
```

These tests cover the two allowlisted HTTP codes, corresponding Profile guidance,
explicit gateway confirmation, explicit renewed sign-in, preservation of the
recovery warning across same-target refreshes and credential/lease changes, new
authorization generation recovery, and stale response fencing. Independent review
found no concrete issue in those paths or the backend's narrow active-parent
classification. Ordinary failures retain redacted generic messages.

Focused architecture check:

```sh
.venv/bin/python -m unittest tests.architecture.connections.test_connection_lifecycle_boundaries tests.architecture.capabilities.test_accepted_agent_tools_adrs -q
# 59 tests, 4.302s: 58 passed; ADR-159 currently has 403 lines against its
# 400-line guard. This slice did not change that ADR. Connection boundary checks passed.
```

This check failure is recorded rather than weakened or silently treated as a
passing gate. The work remains focused R&D; no exhaustive suite, release artifact,
compatibility repin or canonical qualification was run.

### The earlier approved-operation refusal: reproduced SQLite reader cycle

A deterministic real OAuth-to-Profile-to-executor regression reproduced a second
concrete defect. OAuth readiness held its canonical SQLite read snapshot, then
the source join borrowed published runtime declarations. That borrow independently
read the committed runtime frontier on another SQLite connection. A concurrent
writer waiting to commit needed the first reader to release; the second reader
waited for that writer. Its timeout became a `ValueError` and then the executor's
generic `ToolOAuthPreparationUnavailable: authorization_required` refusal.

The test forces only this ordering after the source join owns the read snapshot.
It shortens only the fixture's independent reader timeout to 250 ms; production
timeouts and database mode are unchanged. Before correction, the actual executor
failed in 17.920s with the same misleading reason and without dispatch. The live
failure's timing is consistent with this defect, but no original source-location
trace exists to prove that it was this exact historical occurrence.

The correction borrows the existing inert runtime source inputs before opening
the canonical read and performs its final frontier validation after that read
closes. Fresh source, activation, connection, registration, credential and
recipient joins remain inside the original snapshot. This ordering applies to
the four existing owners: standalone MCP readiness, typed OAuth readiness, saved
catalog observation and the final catalog bearer check. There is no new global
lock, cached authorization, provider exception, deadline extension or effect
retry. The source join can no longer open the nested borrow itself.

The exact forced-ordering regression now completes with one synthetic MCP
dispatch and a successful durable settlement. The targeted diagnostic test and
four content-free diagnostic unit tests also passed: six tests in 35.708s. The
credential-preparation refusal catch now records a controlled stage and bounded
Core source locations, never exception prose, credentials, arguments or external
file paths. Permission and uncertain-outcome classifications remain unchanged.

Exact contention/diagnostic verification:

```sh
.venv/bin/python -m unittest tests.integration.agents.function_tools.execution.test_oauth_remote_execution.OAuthRemoteToolExecutionTests.test_oauth_preparation_releases_its_reader_before_rechecking_runtime_frontier tests.integration.agents.function_tools.execution.test_oauth_remote_execution.OAuthRemoteToolExecutionTests.test_pre_reservation_failure_reports_only_host_sites_without_credential_access tests.unit.app.services.agent_sessions.test_function_tool_start_diagnostics
# 6 passed, 35.708s.
.venv/bin/python -m unittest tests.integration.extensions.authorization.catalog.test_saved_catalog_read.SavedCatalogConjunctiveReadTests.test_clock_fences_and_failed_final_read_closure_never_publish_currentness tests.integration.extensions.authorization.catalog.test_saved_catalog_read.SavedCatalogConjunctiveReadTests.test_application_maintenance_does_not_turn_metadata_into_token_readiness tests.integration.extensions.authorization.catalog.test_recipient_history_read.RecipientHistoryReadTests.test_each_dispatch_bearer_callback_owns_one_fresh_recipient_scan tests.integration.extensions.authorization.catalog.test_recipient_history_read.RecipientHistoryReadTests.test_grant_revoked_after_dispatch_marker_blocks_oauth_credential_release tests.integration.extensions.authorization.catalog.test_oauth_mcp.OAuthMcpCatalogTests.test_connection_rename_requires_new_oauth_review_after_explicit_gateway_reselection tests.integration.extensions.authorization.catalog.test_oauth_mcp.OAuthMcpCatalogTests.test_source_change_requires_new_oauth_review_after_explicit_gateway_reselection tests.integration.extensions.authorization.discovery.test_typed_source.TypedOAuthSourceTests.test_ordinary_capability_call_uses_its_exact_oauth_context tests.integration.agents.function_tools.execution.test_oauth_remote_execution.OAuthRemoteToolExecutionTests.test_approved_tool_refreshes_before_its_dispatch_and_preserves_saved_profile_authority tests.integration.extensions.authorization.lifecycle.test_refresh_parent_checks.OAuthRefreshParentCheckTests.test_policy_callback_revocation_is_rejected_before_token_read_or_dispatch
# 9 passed, 106.882s. One unattributed SQLite ResourceWarning, discussed below.
.venv/bin/python -m unittest tests.integration.extensions.authorization.discovery.test_discovery_observation.CustomDiscoveryObservationTests.test_mounted_join_reuses_parsed_sources_but_rereads_registration_and_selection tests.integration.extensions.authorization.discovery.test_discovery_observation.CustomDiscoveryObservationTests.test_mounted_join_cannot_reuse_a_restored_activation_namespace tests.integration.extensions.authorization.discovery.test_discovery_observation.CustomDiscoveryObservationTests.test_cold_ineligible_publication_keeps_full_join_but_rejects_later_invalidation
# 3 passed, 14.329s.
```

Independent source review approved the four production read boundaries and found
one old private helper keyword in a test. That fixture was updated to own the
same outer borrow and its three mounted-observation cases passed. Inert input
fallback, canonical corruption and restored activation rejection remain covered.
Ruff and format checks passed for all ten files in this second slice. Full red,
green and lint command evidence is also retained at
`/private/tmp/branespace-oauth-contention-rd-20260926.md`.

The nine-case run emitted one `ResourceWarning` for an unclosed SQLite connection
during proactive-refresh setup/garbage collection. The allocation was not
reported. Bounded source review found all four changed readers use explicit
connection/snapshot closure, mounted runtime shutdown owns the retained frontier
reader, and the new pending-commit fixture was not used in that nine-case run.
Its origin remains unproven; this is not claimed to be pre-existing or resolved.

After these individual slices passed, the complete disposable actual-plugin
recovery rehearsal passed again on the final source:

```sh
/usr/bin/time -p .venv/bin/python /private/tmp/branespace-mcp-rename-20260926/rehearse.py > /private/tmp/branespace-mcp-rename-20260926/run-final-loopback.log 2>&1
# Exit 0, 22.09s; all recovery assertions passed; cleanups_ok=true.
.venv/bin/python tools/repository/architecture_guard.py --check > /private/tmp/branespace-cloudflare-recovery-20260925/architecture-final.log 2>&1
# Passed: 4,568 source files, 986 Git-owned directories, 708 legacy Python
# packages; 345 warning-threshold findings. This does not override the separate
# ADR-159 document-length test failure recorded above.
git diff --check
# Passed after the source and regression changes.
```

The first attempt at that final rehearsal was denied loopback socket binding by
the tool sandbox (`PermissionError`, 17.62s); its cleanup passed and its failure
log remains `run-final.log`. The succeeding run used approved loopback access and
a different fresh home, `attempt-6ic896ec`, in the same temporary evidence
directory. It made one registration, two token exchanges and two catalog reads,
with zero tool effects; the process exited and its fixture server closed.

The skill's default structure checker also passed these affected scopes, each
using `python3 /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root <scope>`:

- `branespace/app/services/governance/authorizations`
- `branespace/app/services/governance/connections`
- `tests/integration/agents/function_tools/execution`
- `tests/integration/extensions/authorization/discovery`
- `shell/web/src/host/system/connections`
- `shell/web/src/bridge/connections`
- `shell/web/src/bridge/functionTools/profiles`

Implementation is in the source tree; the user's running Core has not been
restarted or patched in memory. Activating the backend correction requires the
next Core restart. Real Cloudflare reauthorization remains a user action, and a
Profile must explicitly select/review its current tool bindings afterward. The
failed tool operation is never replayed automatically. The disposable rehearsal
verified actual plugin lifecycle and HTTP recovery with synthetic external
services, not a live Cloudflare account or full browser-rendered journey.

## 2026-09-26 — Sign-in repair with an older custom-source client registration

Follow-up R&D after the user reached gateway confirmation but “Sign in again”
returned “This step could not be confirmed.” The preceding rename-only rehearsal
did not include an immutable OAuth client registration whose source provenance
was older than the current custom source. This is a distinct missing recovery
transition, not another permission grant to infer or an uncertain effect to retry.

Read-only canonical adapter inspection found the current connection event at
revision 1100 and the active custom source at revision 4. Its current immutable
registration still named source revision 1, with different content and the same
source relation/callback. The saved client-setup journal was `ready`, revision 12,
with connection revision 697 and source revision 1. Account authorization remained
`ready`, generation 1, with no unresolved mutation lease and only its original
authorization/refresh operations. Selected nonsecret metadata is retained at
`/private/tmp/branespace-mcp-reauthorization-20260926/live-metadata.json`.
No live command, credential read, permission change or account sign-in was made.

| Scenario | Expected / actual before correction | Correction and evidence |
| --- | --- | --- |
| Completed client setup and account sign-in; source edit; reopened HTTP setup owner; Sign in again | Fresh explicit client setup should be offered. Actual HTTP result was generic 503 with no new events | Canonical same-source registration with strictly older provenance is classified as registration-required; HTTP now returns a fresh metadata review |
| Same stale registration during ordinary authorization/currentness reads | Old registration remains ineligible | No registration is returned, rebound or reused by the new branch; saved approval/selection checks remain exact |
| Lost or interrupted client-registration response, then source edit and prepare | Preserve uncertainty; no duplicate registration | Existing `outcome_unknown` record and event frontier remain unchanged in the strengthened regression |
| Callback/source change during explicit selection or registration replacement | Refuse stale selection; never substitute another registration | Three existing selection/currentness regressions passed |
| Corrupt registration pointer or graph relation | Fail closed rather than offer authority from corrupted metadata | Existing canonical corruption regression passed |
| Ready account status plus required reauthorization; serialized metadata-review response | Show “Read sign-in settings” after the explicit Sign in again click | Rendered production component + actual Shell bridge/JSON parser regression passed; no signed decision or browser launch occurs automatically |
| Valid `client_metadata_unavailable` setup response | Preserve the owner-defined failure and existing recovery guidance | Found and fixed a separate missing Shell parser literal; serialized-response regression was red before the one-literal correction |

The production backend change is restricted to a canonical `local_operator`
registration for the same resolved active custom source whose recorded source
revision is strictly older. Other mismatches retain their existing refusal. The
existing signed client-setup workflow owns replacement: preparation opens a local
review, and metadata/registration effects still require their separate explicit
approvals. No state-machine, permission, plugin identity or kernel policy change
was introduced. Independent review found no concrete issue, including uncertain
registration preservation.

Focused verification:

```sh
.venv/bin/python -m unittest tests.integration.extensions.authorization.registration.test_client_setup -q
# 11 passed, 26.667s; new edited-source/reopened-owner HTTP regression was red 503 before correction.
.venv/bin/python -m unittest tests.integration.extensions.authorization.registration.test_source_setup.OAuthSourceSetupTests.test_selection_never_defaults_and_rejects_missing_registration_or_changed_callback tests.integration.extensions.authorization.registration.test_source_setup.OAuthSourceSetupTests.test_source_change_during_selection_invalidates_fresh_option tests.integration.extensions.authorization.registration.test_source_setup.OAuthSourceSetupTests.test_registration_replacement_during_selection_never_substitutes_a_record -q
# 3 passed, 13.823s.
.venv/bin/python -m unittest tests.integration.extensions.authorization.registration.test_registration_journal.OAuthRegistrationJournalTests.test_tampered_pointer_and_adjacency_cannot_vouch_for_a_current_registration -q
# 1 passed, 13.502s.
```

From `shell/web`:

```sh
npm run test:interaction -- src/host/system/connections/OAuthConnectionSetup.interaction.test.tsx src/bridge/connections/oauthConnectionClient.test.ts
# 27 passed in 2 files, 3.15s.
npm run typecheck
# Passed after the final rendered-flow test was added.
```

The rendered test sends `replace_existing: true` and current source revision 4
through the real bridge serializer. The backend-shaped HTTP 200 metadata-review
body passes the real parser and exposes an enabled “Read sign-in settings” button.
Only inspect and prepare requests occur; the signer is never invoked and no
browser sign-in or approval is automatic. Arbitrary reason strings and extra
private fields remain rejected. Ruff, format and scoped diff checks passed.
Default structural checks passed both affected registration directories; no
files or dependencies were added to the product or tests.

After the individual slices passed, the disposable actual-plugin rehearsal was
extended to edit both connection and custom source, then close/reopen the HTTP
owners against the same durable home:

```sh
/usr/bin/time -p .venv/bin/python /private/tmp/branespace-mcp-source-recovery-20260926/rehearse.py > /private/tmp/branespace-mcp-source-recovery-20260926/run-1.log 2>&1
# Exit 0, 25.04s, first run; cleanups_ok=true, all_listeners_closed=true.
```

The reopened owner observed persisted ready setup at source revision 1 and current
source revision 2. After the two precise recovery refusals and explicit gateway
confirmation, `/oauth/prepare` returned `metadata_review` with unchanged external
protocol counts. Signed reviews then produced a new registration ID with source
revision 2. Account authorization retained its ID and advanced generation 1 to 2.
Fresh catalog authority was initially missing, was explicitly granted, and a
second distinct catalog discovery succeeded. Counts were two registrations, two
token exchanges, two catalog reads and zero tool calls.

Actual normally installed/enabled/activated plugins were `core.connections`
0.1.2, `integration.mcp` 0.1.0 and `provider.mcp` 0.1.4, with the catalog caller
as in the preceding rehearsal. External OAuth protocol, vault and browser launch
were synthetic; the actual MCP gateway used loopback. Process 9377 exited,
listener 56289 closed, and `lsof` confirmed no listener. The fresh home is
`/private/tmp/branespace-mcp-source-recovery-20260926/attempt-pwm_k1dx`; its
`repair-prepare-response.json` preserves the actual public serialized response.

This is focused R&D evidence, not release qualification or a real Cloudflare
account sign-in. The user must restart Core to load the backend correction, then
complete the newly available explicit setup reviews and account sign-in. No live
service was restarted, no live release was activated, and no failed tool or
uncertain external operation was replayed.

## 2026-09-26 — Stale gateway choices, duplicate Profile tools and receipt recovery

Focused R&D after the user's three observations: misleading input labels,
duplicate MCP selections, and a locked “Try again” draft with a jumping page.
ADR-159's current Accepted exact selection/review and uncertain-outcome rules
remain unchanged. No new authority, persistence schema or automatic retry.

The user's safe diagnostic (`turn=None stage=roles`, ending at
`connections.catalog.discovery:752`) and read-only canonical inspection agree:
the Profile retained gateway snapshot `0207a1d5-58ee-47cf-88a8-1082011f12f1`
(catalog revision 755), while canonical gateway selection revision 2 referenced
`208523e6-f6c5-438d-a6e6-71376a38ff63`. Only the two older completed conversation
turns existed. Browser observation showed repeated submission-receipt GET 503s
beside successful session/stream reads. No live prompt was sent or repeated.
Selected metadata: `/private/tmp/branespace-profile-recovery-20260926/live-binding-metadata.json`.

| Sequence | Expected behavior | Actual evidence and correction |
| --- | --- | --- |
| Explicit gateway reselection, unchanged saved Profile, new submission | Require Profile review before acceptance | Reproduced HTTP 503 instead of 409, with the user's exact safe failure path. A canonically read snapshot mismatch now preserves existing `profile_tools_changed`. The owner still proves non-acceptance and an unreserved exact key before returning that refusal. |
| Missing/unreadable selection; accepted receipt; accepted key after owner restart | Preserve uncertainty and accepted history | Missing selection stays unavailable; accepted receipts stay accepted; an accepted key after restart/catalog change remains uncertain. No new retry path. |
| Select current tools after a connection revision changes | Replace corresponding obsolete reviewed choices, retaining order | Changed selection keys previously appended duplicate rows. Explicit selection now replaces only an unambiguous obsolete binding at the same known connection/source/provider/projection/remote-tool identity. Automatic reconciliation stays strict. Different/unknown accounts, conflicting alternatives and same-label distinct tools stay separate. Replacement works at the 32-tool limit. |
| OAuth review changes without selection-key change | Require explicit review | Separate regression distinguishes review-digest changes from connection-key changes; refreshed options do not automatically accept changed reviewed content. |
| Repeated unavailable receipts with unchanged history | Retain draft and stable transcript; perform reads only | Baseline toggled loading rows and rebuilt transcript/warnings. Background reads are now quiet; full-projection equality preserves DOM, including reading position. Unchanged notices are reused. Failed receipt reads use a 5s interval; confirmed pending work retains 750ms. |
| Two unavailable receipts, then a proved tools-changed refusal | Unlock for explicit repair without repeating submission | Regression verifies preserved draft, Profile review action, stopped polling and exactly one submission. Other-tab turns still cannot satisfy the original receipt. |
| Input-support selector and review | Clear single-choice label | “Files optional” becomes “Text and files”; enum values and capabilities are unchanged. |

Verification from repository root:

```sh
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.profiles.test_catalog_change_response.FunctionToolCatalogChangeResponseTests
# 5 passed, 76.873s. New gateway-reselection regression first failed 503 != 409 in 15.432s.
.venv/bin/ruff check branespace/app/services/governance/connections/catalog/discovery.py tests/integration/agents/function_tool_preparation/profiles/test_catalog_change_response.py
.venv/bin/ruff format --check branespace/app/services/governance/connections/catalog/discovery.py tests/integration/agents/function_tool_preparation/profiles/test_catalog_change_response.py
# Both passed.
.venv/bin/python tools/repository/architecture_guard.py --check
# Passed: 4569 source files, 986 Git-owned directories, 708 legacy Python packages; 345 warning-threshold notices.
```

From `shell/web`:

```sh
npm run test:interaction -- src/host/system/profiles/functionTools/FunctionToolSelectionFields.interaction.test.tsx src/host/system/profiles/functionTools/FunctionToolProfileEditor.interaction.test.tsx
# 50 passed, 2 files, 9.47s.
npm run test:interaction -- src/host/system/profiles/functionTools/FunctionToolSelectionFields.interaction.test.tsx
# Final OAuth/connection fixture distinction: 11 passed, 1.60s.
npm run test:interaction -- src/modules/agentic/turns/receiptRecovery.interaction.test.ts src/modules/agentic/turns/submission.interaction.test.ts src/modules/agentic/sessions/reconnection.interaction.test.ts src/modules/agentic/sessions/readerFollow.interaction.test.ts src/modules/agentic/functionTools/sendReadiness.interaction.test.ts
# 54 passed, 5 files, 2.26s.
npm run test:interaction -- src/modules/agentic/turns/receiptRecovery.interaction.test.ts
# Strengthened 503 -> known-refusal recovery: 12 passed, 1.74s.
npm run typecheck
# Passed for both completed Shell slices; subsequent edits added test assertions only.
```

Scoped whitespace checks passed. Default structure checks passed the changed
Agentic turns/sessions/workspace directories; no entries were added there. The
new selection test keeps its directory at 12 entries. The catalog owner is 997
lines. Independent review found no concrete issue in replacement identity,
asynchronous fences, full-projection comparison or known-refusal propagation.
Existing unrelated work was preserved. Backend details, including the discarded
unproven lock-contention hypothesis and initial fixture correction, are recorded
at `/private/tmp/branespace-profile-recovery-20260926/backend-selection-recovery.md`.

Disposable browser verification used actual SolidJS components, Kobalte controls
and product styles on loopback 5199, with no Core API proxy. Three stale choices
became three current choices after selecting one row and Select all, preserving
docs → execute → search order. The actual input selector displayed and selected
“Text and files”. Browser warnings/errors were empty. Only the fixture tab was
closed; its Vite process stopped and `lsof` confirmed no listener on 5199.
Fixture and observations: `/private/tmp/branespace-profile-recovery-20260926/browser`
and `/private/tmp/branespace-profile-recovery-20260926/browser-evidence.md`.

The existing live owner retains its original failed receipt; source edits do not
rewrite that in-memory result. Loading the fix requires Core restart and Shell
refresh, then explicit review/save of current Profile tools and any requested
Profile authorization. No live restart, sign-in, grant change or retry occurred.
Real Cloudflare account access and paid model calls are outside this evidence.
No exhaustive suite or release-qualification gate was run.

After the slices passed, the disposable integrated rehearsal used normal
onboarding and actual activated Agentic Engine 0.3.25, Ollama 0.1.17,
core.connections 0.1.2, integration.mcp 0.1.0 and provider.mcp 0.1.4 plugins,
plus the providerless catalog caller and source-only core.tools contract.
OAuth, MCP and model endpoints were synthetic local services.

```sh
.venv/bin/python -u /private/tmp/branespace-profile-rebind-20260926/rehearse.py > /private/tmp/branespace-profile-rebind-20260926/run-3.log 2>&1
# Exit 0. Stale gateway choice -> known refusal -> explicit catalog/Profile repair -> completed Run.
```

The old Profile returned 409 after explicit gateway reselection revision 1 → 2,
with zero accepted turns/model/tool calls and unchanged protocol counts.
Explicit current catalog review, replacement of the same Profile, and its
required grant review succeeded. A new submission completed with one inference
through the actual Ollama adapter to the synthetic model server. Counts were two
catalog reads, one client registration and one token exchange. This first
completed rehearsal used a final-only model response and therefore exercised no
tool invocation. Earlier two attempts stopped at corrected fixture assumptions
about presenter HTTP status/response fields, before the target workflow; their
listeners were cleaned up. Process 26487 exited; ports 63499 and 63574 were
independently confirmed closed. Evidence is in `run-3.log` and `cleanup.json`
under `/private/tmp/branespace-profile-rebind-20260926`.

The rehearsal was then extended through actual MCP invocation, retaining normal
exact Web approval instead of stopping at a final-only model response:

```sh
.venv/bin/python -u /private/tmp/branespace-profile-rebind-20260926/tool_execution.py > /private/tmp/branespace-profile-rebind-20260926/tool-run-2.log 2>&1
# Exit 0; stale Profile refusal -> explicit repair -> approved MCP call -> completed Run.
```

The repaired Profile required one normally derived child-presenter, signed exact
operation approval. The real MCP adapter dispatched one `tools/call` to the
synthetic server; canonical reserved/dispatch/settled counts were each one, with
a succeeded settlement. Run `37945dc9-b790-4fb2-a020-3d58735c3ff0` completed; its
receipt reported one attempt and zero unsuccessful attempts. Three model calls
covered proposal, post-result answer and completion finalization; both later
calls verified receipt of the successful synthetic tool result. Total counts:
two catalog reads, one tool call, one client registration, one token exchange,
one exact approval. No permission or approval bypass was used.

The first extended fixture incorrectly expected only two model rounds and
aborted the normal finalizer request. Its tool had succeeded once; the failed
model attempt truthfully left the Run outcome unknown, with no tool replay.
That safe failure is preserved in `tool-run-1.log`. Correcting this fixture
assumption required no product change; the final run used another fresh home.
Process 30711 exited and ports 52913/52994 were independently confirmed closed.
Final evidence and cleanup: `tool-run-2.log` and `tool-cleanup.json` under
`/private/tmp/branespace-profile-rebind-20260926`. This completes the disposable
recovery rehearsal, not live Cloudflare or paid-provider verification.

## 2026-09-26 — Warm-view semantic caching and quiet background refresh

R&D scope: returning to open conversations must reuse unchanged presentation
state, avoid unnecessary semantic queries and keep particles in place during
real refreshes. This is a disposable Shell projection change, not a provider,
authorization, durable caching or release-qualification change. Current
ADR-140/155 freshness rules, with ADR-156's active relevance path, still govern
stale content and canonical revalidation.

The semantic owner discarded its settled query key and continuation whenever
its view deactivated; activation then queried again. The reader hid retained
cards and displayed another skeleton cycle. Conversation activation also showed
a foreground refresh indicator and rebuilt unchanged transcript DOM. Five new
semantic assertions failed before correction (`/tmp/semantic-cache-red.log`);
the focused warm-conversation assertion separately failed on the visible
refresh indicator.

| Scenario | Expected and actual after correction | Regression evidence |
| --- | --- | --- |
| Warm A → B → A, unchanged focus/corpus | Retain settled per-view message projection and exact continuation; no new semantic query; unchanged conversation DOM remains in place during canonical readback | `semantic/neighborhood.test.ts`, `sessions/reconnection.interaction.test.ts` |
| Message and domain-record particles together | Three warm switches keep one query per lane; actual corpus invalidation produces one replacement query per lane | `spatial/records/domainRecordSpatial.integration.test.ts` |
| Sequential and function-tool Profiles through actual Shell/Kobalte tabs | Existing profile cache already retains selection, unsent draft and mounted DOM; profile/model/grant read counts do not increase on warm switches | `WorkspaceChrome.interaction.test.tsx`, Profile selection/loading tests |
| Configuration changes while inactive | Coalesce invalidations; reload current Profile and inspect exact authority on return, including revoked grants | `profiles/selection.interaction.test.ts` |
| Pending semantic read, rapid switching and late reply | Fence abandoned generations; preserve the existing provider queue; late responses cannot replace current state | `semantic/neighborhood.test.ts`, `semantic/workspaceNeighborhood.interaction.test.ts` |
| Corpus/permission invalidation while hidden | Notify presentation immediately, remove continuation, revoke thumbnail URLs and descriptors, and prevent stale navigation without issuing an inactive query | `spatial/media/presentationMedia.test.ts` |
| Warm canonical read fails | Cached result becomes degraded and loses continuation; it is not represented as current | `semantic/neighborhood.test.ts` |
| Slow refresh, failure and recovery | Keep real text cards visible, show quiet Updating/Stale labels, disable actions and remove stale media; no repeated skeleton cycle; current reply restores controls | spatial card/navigation/media and record integration tests |
| Canonical content recovers without a revision change | Compare complete session projection, so recovered text renders even when durable revision is unchanged | `sessions/reconnection.interaction.test.ts` |

No additional Profile cache was added: actual mounted Shell tests demonstrated
that boundary already behaves correctly. No permission decision or provider
result was made durable in the browser. Each open view retains only its bounded
projection; closing/disposal releases it. Total retention still scales with the
number of open views; this work establishes no unlimited-session memory claim.

Review caught and corrected two cache hazards: hidden views initially failed to
notify presentation of invalidation, and the default reader hid the Related
control that carried the only stale label. The final implementation immediately
revokes hidden-view media and labels retained reader cards directly. A further
record-lane regression proved that a status-only refresh left its card controls
visually enabled; retained-card synchronization now applies that fence before
the replacement query settles. Failure and correction are preserved in
`/tmp/semantic-record-label-red.log` and `...-green.log`.

Focused verification from `shell/web`:

```sh
npm run test:interaction -- src/host/workspace/composition/WorkspaceChrome.interaction.test.tsx src/modules/agentic/profiles/selection.interaction.test.ts src/modules/agentic/profiles/loading.interaction.test.ts
# 28 passed, 3 files, 2.31s. Profile cache baseline already passed before production changes.

npm run test:interaction -- src/modules/agentic/semantic/neighborhood.test.ts src/modules/agentic/semantic/workspaceNeighborhood.interaction.test.ts src/modules/spatial/records/neighborhood.test.ts src/modules/spatial/records/domainRecordSpatial.integration.test.ts src/modules/spatial/media/presentationMedia.test.ts src/modules/spatial/workspace/mediaPresentation.interaction.test.ts src/modules/spatial/workspace/semanticCards.interaction.test.ts src/modules/spatial/workspace/spatialNavigation.interaction.test.ts src/modules/spatial/workspace/module.interaction.test.ts src/modules/spatial/workspace/spatial.css.test.ts
# 141 passed, 10 files, 5.30s; /tmp/semantic-cache-final.log.

npm run test:interaction -- src/modules/spatial/records/domainRecordSpatial.integration.test.ts src/modules/spatial/workspace/semanticCards.interaction.test.ts src/modules/spatial/workspace/spatialNavigation.interaction.test.ts src/modules/spatial/workspace/module.interaction.test.ts src/modules/spatial/workspace/spatial.css.test.ts
# Final record-state correction: 58 passed, 5 files, 4.99s.

npm run test:interaction -- src/modules/agentic/sessions/reconnection.interaction.test.ts src/modules/agentic/sessions/readerFollow.interaction.test.ts src/modules/agentic/sessions/activity.interaction.test.ts src/modules/agentic/turns/receiptRecovery.interaction.test.ts src/modules/agentic/functionTools/sendReadiness.interaction.test.ts
# 54 passed, 5 files, 2.17s.

npm run typecheck
# Passed after final source edits.
```

The receipt suite initially had four assertions for old failure copy, while
another existing working-tree change deliberately renders unknown start causes
with a Review profile action. Updated those two assertions to the current
presentation, preserving their acceptance/recovery/no-resubmission checks and
the unrelated production change. No effect-recovery behavior was changed here.

From the repository root, `.venv/bin/python tools/repository/architecture_guard.py
--check` passed: 4569 source files, 986 Git-owned directories, 708 legacy Python
packages, 346 size warnings. Scoped skill structure checks passed for Agentic
semantic, sessions, workspace and profiles, spatial, and host workspace
composition; no new source directories or exemptions. Scoped `git diff --check`
passed. Independent review found no remaining concrete defect in this slice.

Disposable Chrome rehearsal then exercised actual ShellCompositionWorkspace,
Agentic and Spatial modules with deterministic synthetic operation responses:

```sh
# cwd: shell/web
./node_modules/.bin/vite --config /private/tmp/browser-view-cache-20260926/vite.config.mjs > /private/tmp/browser-view-cache-20260926/vite.log 2>&1
# Isolated loopback 5198; no Core proxy. All effect operations reject.
```

After both views settled, three tab switches added zero Profile, model,
authority or semantic reads (counts remained 2/2/2/4); canonical session reads
continued asynchronously (5 → 8). Visible profile-loading indicators and
skeletons remained zero, and existing cards appeared immediately. The first
observation of B had invalidated A's earlier candidate generation, accounting
for the initial semantic count of four; this was not claimed as a warm-cache
hit. A held query after a real corpus revision retained labelled inert cards.
An overlong hold correctly fenced its late reply; a subsequent explicit corpus
revision and timely completion restored current cards without a skeleton cycle.

A final presentation check used the real pearl-theme and product-workspace
wrappers. The old card remained visible with Updating… and native inert actions;
timely query completion replaced it and restored interaction. Profile/model/
authority reads stayed at one, semantic reads advanced one → two, and there
were zero effects. Inspected images and complete fixture evidence are under
`/private/tmp/browser-view-cache-20260926/`, especially `themed-updating.png`,
`themed-recovered.png` and `evidence.md`. The initial minimal-host screenshots
are retained as behavioral evidence only.

Both owned browser tabs and Vite processes were closed; exit 130 and a separate
`lsof -nP -iTCP:5198 -sTCP:LISTEN` check confirmed no remaining listener. No live
home, Core, permission, model call, or user browser tab was changed. This
frontend-only slice used synthetic transport responses; it adds no actual-plugin
compatibility or production/release-qualification claim, and no exhaustive suite
or release artifact was rebuilt.

## 2026-09-26 — Explain text-profile file conflicts at Send

Mode: R&D. Scope: a conversation with an editable draft but disabled Send.
Read-only inspection of the reported live view showed a selected Agent profile,
three included historical file versions, a disabled attachment picker, no active
turn or permission notice, and a disabled Send whose tooltip incorrectly said
“Send message”. The exact Shell gate is the text-only function-tool execution
profile with nonempty submission attachments. Completed input/output artifacts
are normally selected as bounded context; even generated output files can cause
this conflict on the next turn. This was a missing explanation and recovery
action, not evidence of a permission rejection or a stuck Run.

The composer now projects that existing incompatibility as a standard `UiAlert`
and an accurate Send tooltip. It offers explicit “Exclude files from next prompt”
recovery, retaining stored artifacts, draft text and profile identity. Users can
instead choose a profile supporting Text and files or exclude individual files.
No file is silently discarded and no profile, grant, submission contract or Core
policy is changed. Exclusion covers all eligible history versions, including
those beyond the current bounded selection, so clearing slots cannot backfill
other files. The action is fenced during active, uncertain or disposing work.

| Scenario | Expected and observed | Regression/evidence |
| --- | --- | --- |
| Text-only profile after a completed generated file | Draft editable; Send blocked with visible guidance; no implicit submission | Four focused workspace cases; live DOM inspection identified the previously unlabelled gate |
| Explicit bulk or individual exclusion | Send becomes available, files remain in history, draft/profile unchanged | Workspace controls and disposable browser |
| Select a file-capable profile | Existing file selection retained; conflict disappears | Workspace regression and disposable browser |
| Import a file, then select text-only profile | File and draft retained until explicit choice | Workspace regression |
| Ten eligible historical files exceed the eight-file selection bound | Explicit exclusion prevents hidden backfill after another projection refresh | Composition regression with preview cleanup |
| Active/uncertain turn, authority mutation, import, disposal or unmount | Exclusion changes neither draft nor selection | Eight composition guard cases |

Verification commands and results (working directory `shell/web` unless noted):

```bash
npm run test:interaction -- src/modules/agentic/functionTools/sendReadiness.interaction.test.ts -t 'explains'
# Before implementation: 3 failed, 18 skipped, 1.79s; warning absent.
npm run test:interaction -- src/modules/agentic/functionTools/sendReadiness.interaction.test.ts
# After implementation: 22 passed, 1.95s.
npm run test:interaction -- src/modules/agentic/artifacts src/modules/agentic/workspace/agentic-composer-layout.test.ts src/modules/agentic/workspace/feedback.test.ts
# 57 passed across 8 files, 1.58s; jsdom printed its existing scrollTo notices.
npm run test:interaction -- src/modules/agentic/functionTools/sendReadiness.interaction.test.ts src/modules/agentic/artifacts/composition.interaction.test.ts
# Final expanded regression set: 37 passed, 1.86s.
npm run typecheck
# Passed, including the final added tests.
```

From the repository root, the skill's
`check_repository_structure.py --root shell/web/src/modules/agentic/<scope>`
passed for each of `artifacts`, `functionTools`, and `workspace`; `git diff --check`
also passed. Independent review found no material remaining defect in this
bounded fix. Production/release qualification and paid model/tool calls were
not run. The browser fixture validates Shell behavior with deterministic
responses; no new plugin compatibility is claimed. No live profile, permission,
file selection or submission was changed by the investigator. Vite picked up
the source change automatically; no Core restart or manual user-tab reload was
performed.

The actual Shell workspace was exercised against a disposable fixture at
`http://127.0.0.1:5197` with no Core proxy and rejecting effect operations:

```bash
# cwd: shell/web
./node_modules/.bin/vite --config /private/tmp/browser-attachment-compatibility-20260926/vite.config.mjs
```

The standard warning and action were visible on desktop and at a 430-pixel
viewport. Explicit exclusion enabled Send and preserved the draft/report;
choosing the compatible profile kept the file included and enabled Send.
Counters remained at zero effects. Inspected screenshots are preserved in
`/private/tmp/browser-attachment-compatibility-20260926/`: `conflict.png`,
`excluded.png`, `compatible-profile.png`, and `narrow-conflict.png`.
A source edit caused Vite HMR during the first profile-switch observation; that
observation was discarded and repeated after source stabilized. The fixture tab
and temporary group were closed, its sole Vite PID 75677 was stopped, and
`lsof -nP -iTCP:5197 -sTCP:LISTEN` confirmed no remaining listener. Live services
were left running.

## 2026-09-26 — Saved computer disappears after worker consumption

Mode: R&D. The profile editor retained its saved computer selection but offered
only “Saved computer unavailable”. Read-only live inspection confirmed the local
macOS provider was loaded with its handler registered, no source/activation
errors, and zero durable quarantined resources. Authenticated computer-resource
inspection returned one resource with `execution_ready=false` and
`unavailable_code=supervisor_unavailable`. Changing input support does not alter
the saved computer identity. Safe evidence is retained in
`/private/tmp/computer-availability-20260926/live-observation.json`.

Reproduction identified a concrete lifecycle gap: freezing a worker into an
operation consumes the resource's idle readiness slot. Inspection treated that
empty slot as permanent unavailability, including after the unused operation
lease closed. A failed initial supervisor launch had the same recovery gap.
Explicit operation preparation could replenish it, but profile composition
filtered the computer out before preparation could be reached.

The runtime inspection now replenishes missing readiness through the existing
supervisor manager, after fresh exact runtime, host, declaration, policy and
binding validation. Quarantine prevents even that readiness work. Existing
taint and identity-invalidated states remain closed. Readiness replacement is
separate from a frozen operation: it neither replaces its worker nor invokes,
replays or authorizes an operation. This follows Accepted ADR-122's existing
pre-T1 readiness boundary and ADR-163's exact stable selection; no contract,
permission, persistence or plugin-specific Core behavior was added.

| Scenario | Expected and observed | Evidence |
| --- | --- | --- |
| Initial worker launch fails, then readiness becomes possible | Same resource becomes selectable without preparing an operation | Focused ownership regression |
| Worker frozen into an operation, with lease open or closed | Fresh idle readiness; original lease identity, state and invocation count unchanged | Focused ownership regression |
| Repeated inspection of ready worker | No repeated worker launch | Existing and expanded ownership tests |
| Changed/malformed declaration, quarantine or manager refusal | Remains unavailable; no fallback or operation invocation | Focused negative cases |
| Real installed macOS plugin: inspect → prepare → freeze → close unused lease → inspect | Old method stays unavailable; patched method returns ready with same reference and selection | Disposable real-plugin rehearsal |

The rehearsal installed, enabled and activated Local macOS Computer Provider
0.3.1 from its explicit source root into separate disposable homes. It used real
clean-exec workers without a model call, T1 admission or computer payload.
The baseline restored only the original inspection method from immutable commit
`e108f741aed9f1e926e679a6e2bf7e04a2ec1587` inside the disposable process; the working
tree was never reverted. Exact final commands from the repository root:

```bash
.venv/bin/python -u /private/tmp/computer-readiness-rehearsal-20260926/rehearse.py baseline-final unavailable --baseline
.venv/bin/python -u /private/tmp/computer-readiness-rehearsal-20260926/rehearse.py patched-final ready
```

Both exited 0, respectively proving the expected failure and recovery. Final
JSON evidence records one baseline and two patched supervisor processes with
exact `EXACT_EXITED` custody after cleanup. The same directory's README explains
earlier fixture setup and expectation corrections; only `baseline-final` and
`patched-final` establish the final result.

Focused checks from the repository root:

```bash
.venv/bin/python -m unittest tests.integration.extensions.runtime_computer.test_plugin_runtime_computer_supervisor_ownership
# 19 passed, 0.075s.
.venv/bin/python -m unittest tests.system.computer.supervision.test_computer_supervisor_manager_launch_recovery.ComputerSupervisorManagerLifecycleTests.test_unpublished_attached_proxy_fences_same_seal_until_exact_cleanup tests.system.computer.supervision.test_computer_supervisor_manager_launch_recovery.ComputerSupervisorManagerLifecycleTests.test_failed_restart_fences_same_seal_until_predecessor_exact_cleanup tests.system.computer.supervision.test_computer_supervisor_manager_launch_recovery.ComputerSupervisorManagerLifecycleTests.test_preclaim_restart_failure_does_not_fence_ready_predecessor
# 3 passed, 0.449s.
.venv/bin/python -m ruff check branespace/app/services/extensions/runtime/computer/computer_mount_state.py tests/integration/extensions/runtime_computer/test_plugin_runtime_computer_supervisor_ownership.py
# All checks passed.
.venv/bin/python -m unittest tests.integration.extensions.runtime_computer.test_plugin_runtime_computer_supervisor_ownership tests.integration.extensions.runtime_computer.test_plugin_runtime_computer_catalog_inspection
# Earlier broader check: 34 tests, 3 failures, 0.409s (before final added regression).
git diff --check
# Passed.
```

The broader check exposed three existing UUID-fixture failures in catalog
inspection: `test_duplicate_generated_resource_reference_omits_the_later_alias`
(two resources versus expected one),
`test_records_are_stable_per_catalog_and_rotate_across_mounts`, and
`test_selection_is_stable_across_mounts_and_resolves_each_fresh_reference`
(resource UUID ending `001` versus expected `011`). Restoring exactly the two
changed methods from HEAD through parsed AST inside an isolated Python process
reproduced those same three failures in 0.010s. Their tests were not changed.
The separate stale ownership assertion that only preparation restarts a dead
idle worker already failed against the current baseline; its expectation now
matches the preexisting inspection recovery behavior. New regressions reproduced
the missing-slot failure before the fix and preserve frozen-lease identity,
zero invocations, both quarantine forms and runtime-artifact drift rejection.

Scoped skill structure checks passed for the computer runtime and its
integration-test directory, with no exclusions beyond generated bytecode and
no new exceptions. Source maximum is 1,000 lines; tests maximum is 821 lines.
Final review found no permission, durable identity, kernel ownership or effect
retry change. The preexisting catalog-fixture failures remain an explicit gap.

The live inspection does not distinguish a consumed idle slot from every
supervisor failure or invalidation latch, so its precise in-memory cause was
not directly proved. The reproduced defect matches the reported state. The
running Core and open profile editor were left unchanged; loading the Python
fix still requires a user-controlled Core restart. No release qualification,
exhaustive suite, release artifact rebuild or live operation was performed.

## Reindex success with retained recovered receipts — 2026-09-26

R&D, following the report that a successful reindex did not restore Normal.
Read-only inspection confirmed one active `indexing_outcome_unknown` episode
and a current complete promoted generation for the same source and authority.
The episode retained three historical attempts: an exact `not_committed` abort,
a recovered and finalized attempt invalidated before promotion, and a recovered
and promoted attempt later invalidated by its successor. Both completed attempts
retained their exact finalization receipts and had no in-flight operation.
Content-free evidence is saved at
`/private/tmp/indexing-settlement-live-20260926.json`; it contains no conversation
content, credentials or model output. The inspection did not resolve the live
episode or otherwise write to the user's home.

The maintenance owner's recovery predicate accepted only historical abort
proofs. It rejected positive completed-finalization receipts, and an additional
startup guard skipped these episodes before evaluating the current promotion.
This was a stale failure-resolution defect, not evidence that the user's latest
reindex failed.

The owner now recognizes invalidated attempts with complete, receipt-backed
finalization and no in-flight operation, alongside the existing exact abort
proof. It checks every unknown attempt retained in the episode independently
from current index availability. Startup uses that same proof path. Existing
scope, source revision, authority, transaction revalidation, failure revision
and pending recovery fences remain in force. Resolution appends its event;
historical Jobs, outcomes and observations are unchanged. This implements the
existing Accepted ADR-161 receipt/checkpoint and ADR-167 owner-resolution
contracts. No kernel, plugin, permission, schema or UI coupling was introduced.

| Scenario | Expected and observed | Regression evidence |
| --- | --- | --- |
| Abort → recovered finalization invalidated before promotion → recovered promotion superseded → current promotion | Every old attempt independently proved; incident resolves while old records and events remain | Mixed-history integration regression |
| Exact receipt recovery and promotion, but resolution publication missed | Startup appends missed resolution without executing work | Same-Job restart regression |
| Mixed historical settlements with missed resolution | Startup accepts all retained proof and current availability | Mixed-history restart regression |
| Missing Job, in-flight attempt, partial coverage, absent receipt or foreign scope | Incident remains active | Negative proof subcases |
| Historical proof changes inside transaction | Resolution withheld | Transaction recheck regression |
| New failure observed after availability check | Older proof cannot clear newer observation | Revision-fence regression |

The three new positive scenarios failed against the original implementation
before the fix (14.284s), then passed (14.671s). Focused verification from the
repository root:

```bash
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement
# 19 passed, 18.989s.
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance tests.integration.substrate.operational_failures.test_index_rebuild
# 18 passed, 41.892s.
.venv/bin/python -m unittest tests.integration.substrate.status.test_operational_failures.OperationalFailureTests.test_direct_owner_resolution_cannot_bypass_unsettled_recovery tests.integration.substrate.status.test_operational_failures.OperationalFailureTests.test_unknown_request_terminal_proof_cannot_clear_newer_observation tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_kernel_does_not_import_concrete_layers tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_branespace_source_does_not_import_top_level_plugins tests.architecture.repository.test_accepted_operational_failure_adr
# 7 passed, 15.709s.
.venv/bin/python -m ruff check branespace/app/services/operational_failures/relevance.py tests/integration/substrate/operational_failures/test_relevance_settlement.py
# All checks passed.
.venv/bin/python -m ruff format --check branespace/app/services/operational_failures/relevance.py tests/integration/substrate/operational_failures/test_relevance_settlement.py
# 2 files already formatted.
```

Read-only evaluation of the patched proof against the live history accepted all
three historical attempts and confirmed the promoted metadata remains current.
This is evidence that the reported episode has sufficient settlement proof,
not a claim that its resolution has already been applied to the running Core.

After focused tests passed, a disposable integrated rehearsal used real installed
Ollama 0.1.17 and LocalVector 0.1.3 snapshots from the known synthetic
`/private/tmp/branespace-owner-recovery-20260925/home` onboarding fixture. It
copied no live data. A loopback-only deterministic Ollama fixture on port 8878
supplied the model protocol, with no real or paid model call. The rehearsal
executed an explicitly confirmed reindex, dropped a real committed FINALIZE
reply, recovered its exact receipt, archived a synthetic conversation before
promotion, and promoted a successor through normal owner operations.

```bash
.venv/bin/python -u /private/tmp/branespace-indexing-finalization-recovery-20260926/rehearse.py home-run3
# Exit 0: baseline Alternate/1 issue -> patched Normal/0 issues.
```

The original owner functions were extracted from immutable commit
`e108f741aed9f1e926e679a6e2bf7e04a2ec1587` only inside the disposable process.
They reproduced the stuck issue after successful promotion. Restoring the
patched functions and invoking normal existing-failure reconciliation against
the identical durable facts restored Normal. The old Job and receipt stayed
unchanged; the full history prefix remained with one appended resolution.
Repeated reconciliation remained Normal. Reconciliation made zero embedding or
inference calls; currentness validation made metadata reads (`/api/show` and
`/api/tags`). The owned runtime and fixture server were stopped, with the server
thread confirmed stopped. Final evidence and setup corrections are retained in
`/private/tmp/branespace-indexing-finalization-recovery-20260926/`.

Independent review found no concrete defect in the bounded proof expansion.
Both affected source/test directories passed the skill's structure checker
using its default policy, with only generated bytecode excluded and no added
exceptions. `git diff --check` passed. There were 44 focused regression and
architecture checks in total. No exhaustive suite, release qualification,
artifact rebuild, live reindex or live repair was run. User-controlled Core
restart is required to load the patch; startup then checks current authority,
availability and the retained receipts before resolving this exact episode.

## Local image requested during a function-tool Run — 2026-09-26

Diagnosis and proposal only, at the user's request. Read-only inspection of
session `e83773ce-0a2a-48d4-b56b-f02409a5cda4` confirmed completed Desktop
listing, followed by an image-recognition turn with zero accepted artifacts,
three successful Cloudflare tool calls, no computer call and an unresolved
fourth model invocation. This proves neither external model dispatch nor the
underlying exception. The image itself and live runtime were untouched.

The current contracts lack same-Run acquisition/admission of a newly discovered
local file into visual model input. Initial attachment encoding works; paths,
computer streams and workspace files do not implicitly become image input.
Eleven focused offline checks and a synthetic import/encoding probe passed.
A separate deterministic probe found overclassification of a host context
construction failure as unknown despite zero provider calls; the live cause
remains unproved. Existing unknown outcomes were not resolved or retried.

The [investigation and proposed boundary](../design/artifacts/local-file-model-context-investigation.md)
records exact evidence, commands, ownership, alternatives and a bounded scenario
matrix. The proposed extension reuses the computer, artifact and contextual
model owners with explicit acquisition and disclosure authority. It requires
ADR review before implementation; no product code or authority was changed.

## Exact file acquisition during a Run — implemented 2026-09-26

R&D after the user approved the preceding proposal. Accepted ADR-159 and its
existing companion were amended with reciprocal ADR-122/123/136 metadata.
The previous diagnosis remains historical evidence; this implementation does
not settle or repeat the live Run's unresolved model call.

The optional contextual function-tool v2 profile now has a separately declared
critical acquisition callback for its selected computer. The macOS plugin owns
the bounded native read. Core consumes a signed exact read approval before
dispatch, retains the acknowledged acquisition Move, imports its exact snapshot
through the existing artifact owner, and requires a separate signed disclosure
review before any new model material is released. Initial and acquired files
share the existing eight-file/16 MiB budget. The engine sees metadata only.
No model name, tool brand or concrete filesystem implementation was added to
kernel policy.

The captured version is separate acquired-input provenance, including when a
later operation fails. Explicit later attachment reuses that version rather
than rereading a path. Acquired-only provenance is excluded from automatic
history input. The existing attachment/disclosure contracts govern an explicit
subsequent submission.

| Sequence or fault | Expected and actual result | Regression/evidence |
| --- | --- | --- |
| Exact read → immutable import → exact disclosure → next model call | Original synthetic bytes reach the recording provider; Run completes | Four hosted HTTP cases, actual installed macOS plugin; one uses actual installed Engine |
| Source overwritten between read and disclosure | Next model and later content endpoint still receive the captured bytes | Hosted HTTP mutation/retrieval assertions |
| Read denied / disclosure denied | Zero file bytes at model in both cases; only disclosure denial retains a local acquired snapshot | Separate signed decisions and HTTP projection assertions |
| Missing/oversized/symlink/special/replaced file | Bounded known refusal, no partial acquired payload | Native reader and supervisor fixtures |
| Lost acquisition response or terminal acknowledgement | Run remains uncertain and cannot repeat acquisition | Lifecycle, real worker IPC and callback regressions |
| Cancelled delivery after acknowledged T2 | No worker delivery; known-settled resource is released | Production callback/shared SQLite lifecycle regression |
| Missing exact terminal readback | Resource remains quarantined; no artifact admission | Adversarial callback regression |
| Changed source, Run, worker, receipt, content, model authority or disclosure | Material is withheld; exact existing facts remain | Custody and approval regressions |
| Initial files plus repeated captures | Cumulative count and bytes cannot reset per callback | Eight-file/16 MiB custody regressions |
| Completed acquisition before next model callback | New role admitted only in exact optional v2 prefix | Reproduced full HTTP failure, then prefix regression and successful rerun |
| Failed/unknown turn with acquired snapshot | Verified snapshot remains inspectable and explicitly selectable; no default history inclusion | Four canonical projection/reuse regressions |
| Provider context construction throws before entry | Known failed model Move, zero provider calls | Invocation regression |
| Provider or cleanup throws after entry | Existing uncertain outcome retained, no retry | Invocation regression |
| Browser read and disclosure reviews | Distinct standard alert panels; long material and narrow screen retain reachable actions | Real browser with controlled protocol fixture |

Focused commands and results from the Core repository:

```bash
.venv/bin/python -m unittest -q tests.unit.app.services.agent_tools.test_computer_artifact_worker tests.unit.app.services.agent_tools.test_function_tool_worker_context tests.unit.agents.runs.test_sequential_agent_worker_semantic_protocol tests.integration.agents.function_tools.execution.test_worker_custody_protocol
# 56 passed, 3.711s.
.venv/bin/python -m unittest -v tests.unit.computer.resources.test_artifact_acquisition tests.integration.extensions.runtime_computer.test_artifact_acquisition_registration tests.system.computer.supervision.test_computer_artifact_acquisition tests.system.computer.supervision.test_computer_supervisor_worker tests.system.computer.supervision.test_computer_supervisor_wire tests.integration.extensions.runtime_computer.test_plugin_runtime_computer_facets tests.system.computer.supervision.test_computer_supervisor_execution_lifecycle.ComputerProviderSupervisorTests.test_provider_failure_after_dispatch_is_unknown_and_never_retryable
# 63 passed, 0.891s.
.venv/bin/python -m unittest tests.integration.agents.artifact_approvals.test_approvals tests.integration.agents.function_tool_preparation.submissions.test_web_controls.FunctionToolWebHttpBoundaryTests
# 20 passed, 14.166s. Final strict event-schema edge also passed alone, 13.128s.
.venv/bin/python -m unittest -v tests.integration.agents.function_tools.execution.test_artifact_callback tests.integration.capabilities.invocations.test_capability_invocation_preflight.CapabilityInvocationPreflightTests.test_computer_artifact_acquisition_requires_its_dedicated_approval_route tests.integration.agents.function_tools.execution.test_callback_lock_order
# 8 passed, 53.102s. Two custody publication/unknown-ack regressions passed after
# adopting existing callback-gate-before-SQLite transactions, 26.844s.
.venv/bin/python -m unittest -q tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.capabilities.test_computer_artifact_acquisition_adr
# 37 passed, final run 0.521s.
```

The complete installed-plugin HTTP command was run in focused cases:

```bash
BRANESPACE_ARTIFACT_COMPUTER_PLUGIN_ROOT=/private/tmp/computer-artifact-provider-20260926/plugins/provider.computer.local_macos BRANESPACE_ARTIFACT_ENGINE_PLUGIN_ROOT=/private/tmp/branespace-computer-artifact-engine-20260926/work .venv/bin/python -m unittest -q tests.integration.agents.function_tool_preparation.coordinators.test_artifact_acquisition.ComputerArtifactHostedHttpTests.test_real_provider_read_and_separate_disclosure_preserve_exact_snapshot
# 1 passed, 17.633s.
BRANESPACE_ARTIFACT_COMPUTER_PLUGIN_ROOT=/private/tmp/computer-artifact-provider-20260926/plugins/provider.computer.local_macos BRANESPACE_ARTIFACT_ENGINE_PLUGIN_ROOT=/private/tmp/branespace-computer-artifact-engine-20260926/work .venv/bin/python -m unittest -q tests.integration.agents.function_tool_preparation.coordinators.test_artifact_acquisition.ComputerArtifactHostedHttpTests.test_read_denial_has_no_acquisition_or_model_material tests.integration.agents.function_tool_preparation.coordinators.test_artifact_acquisition.ComputerArtifactHostedHttpTests.test_disclosure_denial_retains_acquisition_without_model_material tests.integration.agents.function_tool_preparation.coordinators.test_artifact_acquisition.ComputerArtifactHostedHttpTests.test_real_engine_and_computer_complete_normal_http_turn
# 3 passed, 53.318s.
```

After adding canonical projection/content checks and incrementing only Engine
source identity to 0.3.26, the real Engine case passed again (18.676s) with
`BRANESPACE_ARTIFACT_ENGINE_PLUGIN_ROOT=/private/tmp/branespace-artifact-engine-version-20260926/work`.
The two denial cases with the new projection assertions also passed (34.673s).
These used deterministic model responses and isolated loopback fixtures, with
normal installation, enablement, activation, profile selection and real signed
HTTP approvals. Source bytes in both sibling repositories were verified against
the tested staged sources before and after application. All owned supervisors,
test clients, temporary homes and loopback fixture servers were cleaned up.

Engine strategy/real worker IPC command, from its staged source directory:

```bash
BRANESPACE_REPO=/Users/ivansivak/dev/projects/branespace /Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest -q tests.test_function_tool_runtime_provider tests.test_sequential_runtime_provider.SequentialWorkerStrategyTests
# 57 passed, 2.975s. Later version-only manifest tests: 3 passed, 0.001s.
```

Native plugin reader command, from Core:

```bash
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python -B -m unittest discover -s /private/tmp/computer-artifact-provider-20260926/tests -p test_macos_artifact_acquisition.py -v
# 17 passed, 0.184s.
.venv/bin/python -B /private/tmp/computer-artifact-supervisor-20260926/rehearse.py
# Exit 0: 1,048,832 exact bytes; missing/oversized refusal; one-use handles;
# all three child supervisors reaped.
```

Safe HTTP failure evidence is retained at
`/private/tmp/computer-artifact-http-failure.json`. Exact slice commands, results
and limits are also recorded in the
[implementation report](../design/artifacts/local-file-model-context-investigation.md).
Invocation context-construction, cleanup and provider-exception regressions
passed together (3 tests, 39.688s); malformed returned output passed separately
(13.491s). Eighteen invocation diagnostic/membrane unit tests and four adjacent
capability invocation integration tests passed. These outcomes establish the
proven pre-handler distinction, not the cause of the original live failure.

Known wider-check gaps were preserved rather than repaired incidentally:

- HTTP route inventory omits the existing Notifications attention route.
- After adding this slice's explicit package entries, package layout reports
  three already tracked Relevance files omitted by the existing inventory:
  `query/settlement.py`, `query/response_validation.py`, `runtime/query_recovery.py`.
  The 35 import-boundary checks passed; the package inventory test still fails.
- The older generated-PDF HTTP fixture fails in unchanged strict Agent response
  validation before reaching acquired-file projection.
- Some older Engine checks reference removed test helper modules; broader
  capability checks have existing catalog-layout/reverse-import assumptions.
- An existing Shell request-count test expects one request where the unchanged
  transport-loss handler already issues an additional reachability probe.
- The adjacent Shell composition test's exact submission expectation omits
  `runControls`, which the unchanged submission path already supplies.

The new focused acquisition checks do not claim to make these broader checks
green. No exhaustive suite, release qualification, registry publication, GUI
upgrade or paid-model/real-image recognition test was run. Unsupported origins,
profiles and provider combinations remain explicit in the implementation report.

Structure: changed Python/TypeScript files and affected source leaves satisfy
the skill's 1,000-line/15-entry/layout limits. The user explicitly approved one
bounded exception on 2026-09-26: `plugins/core.agent_runtime/plugin.json` may
retain its single-file manifest layout at **2,082 lines** (previously 2,076).
Approval owner: repository owner in this conversation. Review on 2026-10-26, or
before further growth. This does not waive any other file, layout or size limit.
Final Ruff lint and formatting passed for all 91 changed Python files;
`git diff --check` passed. No live home, permission, active release, original
uncertain Run or running service was changed.

Final historical-projection review added exact integer schema-version checking;
the persisted JSON `true` corruption regression passed (13.277s). This changes
neither the acquired-file DTO nor disclosure authority. Sibling source
`git diff --check` and Ruff checks passed; the latter used `--no-cache` because
the default cache directory is outside the Core workspace's write sandbox.

Web Shell final focused commands:

```bash
npm --prefix shell/web run test:interaction -- src/modules/agentic/functionTools/computerArtifactApproval.test.ts src/modules/agentic/functionTools/functionToolControls.test.ts src/bridge/functionTools/execution/computerArtifactApproval.test.ts src/modules/agentic/workspace/agentic-composer-layout.test.ts
# 55 passed across four files.
npm --prefix shell/web run test:interaction -- src/modules/agentic/artifactInteractions/acquiredArtifacts.test.ts src/modules/agentic/artifacts/composition.interaction.test.ts src/modules/agentic/sessions/presentation.artifacts.test.ts src/modules/agentic/artifactInteractions/textPreview.test.ts src/modules/agentic/functionTools/sendReadiness.interaction.test.ts
# 64 passed across five files.
npm --prefix shell/web run typecheck
# Passed.
```

The acquired-file browser rehearsal used the actual Shell workspace and UI kit
with controlled transport on isolated port 5195. A failed turn's captured file
was initially unselected. Explicit Use added its exact version while retaining
the typed draft; preview read it once; explicit exclusion removed the draft
attachment while retaining the historical card. At 430×850, all actions were
reachable. Counters remained one profile read, one grant read, one content read,
and zero effects. The owned tab and Vite server were closed; port 5195 had no
listener. Evidence and screenshots:
`/private/tmp/browser-acquired-reuse-20260926/evidence.md`. Parent visually
inspected the final narrow-layout screenshot. This browser evidence complements
the separate real-plugin HTTP rehearsal; it is not a real-model recognition test.

Source identities for retest: Agentic Engine **0.3.26**, macOS computer provider
**0.3.2**, and updated Core with its revised steward manifests. These source
changes have not been published to a registry or activated in the live home.

### 2026-09-26 — Semantic lookup contention and transient warning

R&D scope: conversation and record semantic lookup presentation under prolonged
Core admission contention. The fourth typed `relevance.query_busy` response
previously became `unavailable`, even though Core proved the lookup had not
started. A later successful refresh could therefore remove a false failure
warning. Both owner regressions reproduced this before the fix: conversation
problem became `unavailable`; record freshness became `degraded`.

| Scenario | Expected and observed after fix | Regression evidence |
| --- | --- | --- |
| Core refuses admission for more than three attempts, then admits the lookup | Remains waiting, backs off at 2/4/8/10 seconds, and displays the recovered results without a failure panel | Both neighborhood owner tests and rendered Shell workspace interaction |
| View becomes inactive or owner is disposed during the delay | No stale retry | Both owner tests |
| Confirmed permission, indexing, or lookup failure precedes contention | Keeps the confirmed problem until a successful response proves recovery | Parameterized conversation owner regression and existing recovery interaction |
| Response loss or another unclassified failure | No automatic replay of uncertain work | Existing focused owner regressions remain passing |

Only typed pre-dispatch busy refusals gained continued admission attempts;
indexing-pending behavior and uncertain-outcome handling remain unchanged.
No kernel/plugin contract or permission decision changed.

Verification:

```bash
npm --prefix shell/web run test:interaction -- src/modules/agentic/semantic/neighborhood.test.ts src/modules/spatial/records/neighborhood.test.ts -t "prolonged"
# Before production fix: 2 failed, 50 skipped, reproducing false failure.
npm --prefix shell/web run test:interaction -- src/modules/agentic/semantic/neighborhood.test.ts src/modules/spatial/records/neighborhood.test.ts src/host/workspace/composition/WorkspaceIndexingRecovery.interaction.test.tsx
# After fix: 59 passed across 3 files.
npm --prefix shell/web run test:interaction -- src/host/workspace/composition/WorkspaceIndexingRecovery.interaction.test.tsx
# After adapting the new fixture to the existing TypeScript target: 4 passed.
npm --prefix shell/web run typecheck
# Passed.
git diff --check
# Passed.
```

Remaining gap: this demonstrates a concrete cause, not attribution of the
user's specific live incident. The rendered workspace uses controlled operation
responses in jsdom; no live Core, browser, real-plugin rehearsal, model call,
exhaustive suite, or release qualification was run for this bounded Shell change.
No live home or service was modified; no server was started.

### 2026-09-26 — Recurring indexing failure: diagnostics and reporting recovery

R&D scope: attribute the recurring live `indexing_failed` observation and
reproduce maintenance/recovery interactions without changing the live home.
The original exception remains **unattributed**; passing disposable tests are
not proof that the live trigger is fixed.

Read-only inspection through existing data-layer stores found two episodes on
`core.conversation.messages`: observed at 16:50:10.816Z and resolved at
16:51:16.962Z; observed at 16:54:46.272Z, updated at 16:55:45.701Z, and resolved
at 16:55:53.765Z. Both recovered without a manual rebuild. The later Job had
complete coverage, a settled finalization and no in-flight operation. Recent
eligible messages were short (9–414 characters). The sampled local embedding
HTTP responses were successful, which does not establish the cause of the
maintenance failure. Content-free evidence is retained in
`/private/tmp/branespace-indexing-20260926-observations.json`.

| Scenario | Expected / actual result | Fix and regression evidence |
| --- | --- | --- |
| Unexpected exception while selecting, acquiring or driving a maintenance Job | Previously returned a generic retry without retaining its cause | Added bounded local diagnostics with stage, Job/operation identity, fixed exception families and Core code locations; excludes exception prose, locals, provider paths and arbitrary class names |
| Exact receipt lookup or checkpoint settlement fails | Preserve the exact operation; never redispatch an uncertain effect | Diagnostics cover both paths; regressions include logger failure and failure after checkpoint commit, proving no effect replay |
| A recovery proof read or resolution publication temporarily fails after promotion | Keep the already durable issue until proof succeeds | Previously created a permanent reporting-incomplete marker; now retains the issue and emits `stage=report_resolution`. Read/proof/publication fault fixtures subsequently resolve the episode without a marker |
| Ordinary successful progress needs no failure observation | No failure-reporting read is necessary | Successful progress now skips that read; injected read failure cannot poison reporting completeness |
| A required failure observation cannot be recorded | Withhold Normal status because evidence may be missing | Existing completeness marker remains mandatory; regression proves this behavior is preserved |
| Real plugins advance sources, lose a receipt, restart, change permissions/releases/dimensions and serve overlapping queries | Recover according to exact owner contracts | Disposable reliability rehearsal passed with actual LocalVector, CRM and Conversations lifecycle and a deterministic embedding provider; 15 embedding calls |
| Concurrent HTTP session/turn writes and actual-plugin maintenance | Promote the resulting index without unresolved failures | 16 submissions passed; zero unresolved operational failures |

The reporting fix follows ADR-167: unavailable resolution proof does not lose a
new observation. It supplies neither success proof nor permission to retry an
uncertain effect. Plugin algorithms and settings remain unchanged.

Focused verification:

```bash
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance
# 17 passed, 30.266s.
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement tests.unit.app.services.relevance.test_maintenance_worker tests.architecture.repository.test_accepted_operational_failure_adr
# 32 passed, 19.059s; includes three governing ADR checks.
.venv/bin/python -u -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins --work-dir /private/tmp/branespace-index-rehearsal-20260926-8be96
# Exit 0, 66.54s.
.venv/bin/python -u /private/tmp/branespace-index-concurrent-http-8be96.py
# Exit 0, 6.16s.
.venv/bin/python -u -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins --work-dir /private/tmp/branespace-index-rehearsal-final-20260926-34af2
# Final tree after the reporting fix: exit 0, 67.79s.
.venv/bin/python -u /private/tmp/branespace-index-concurrent-http-final-34af2.py
# Final tree: exit 0, 6.32s; 16 submissions, zero unresolved failures.
```

Integrated logs are `/private/tmp/branespace-index-rehearsal-20260926-8be96.log`
and `/private/tmp/branespace-index-concurrent-http-8be96.log`. The additional
concurrent probe uses the existing deterministic turn fixture; it does not
exercise real inference. Owned test processes exited and clients were closed.
Final-tree logs are
`/private/tmp/branespace-index-rehearsal-final-20260926-34af2.log` and
`/private/tmp/branespace-index-concurrent-http-final-34af2.log`. Ruff check and
format check passed for the six changed backend/test files, as did the scoped
source-size/directory-entry review and `git diff --check`.
No live state, releases, permissions or services were changed; no paid model
calls, exhaustive suites or release qualification were run.

Remaining gaps: the old reporting-incomplete marker is still present in the
live home. Its original cause was not retained, so this patch deliberately
does not erase it or claim complete historical evidence. The user restarted
Core with the new diagnostics and has reported no new terminal error yet;
the latest read-only sample contains zero active failure episodes. A separate
disposable boundary probe found that a 32,769-character canonical message
exceeds the current embedding contract, while 32,768 succeeds. That requires
a separate bounded passage/contract correction; it does not explain these
short-message episodes. No arbitrary limit increase was applied.

### 2026-09-26 — Retained MCP results invalidated an unrelated image approval

R&D scope: the repeated local-image request failed after earlier MCP results
had entered the same Run. Read-only durable inspection found a prepared file
read review, but no completed file acquisition or model disclosure. The read
review was invalidated at `16:59:10.907Z`, just 113 ms after the earlier MCP
catalog readiness expired at `16:59:10.794Z`; the review's own deadline was
`17:02:27Z`. The Run subsequently recorded `model_inference_failed`.
Content-free evidence: `/private/tmp/branespace-artifact-approval-expiry-20260926.json`.

The disposable reproduction established the cause: model currentness rechecked
already acknowledged MCP result sources through the **new invocation** readiness
path. Expiry of that five-minute catalog window therefore invalidated an
otherwise current image approval before any image bytes were read. This was
independent of the indexing incident and did not establish a provider image
format failure.

The fix gives retained-result disclosure a distinct application currentness
path. It keeps the original readiness revision, complete canonical lineage,
permanent mismatch quarantine, exact route/release, current recipient,
connection, source/model grants and live Run custody. It skips only invocation
freshness for already acknowledged results. New calls retain their original
deadlines; no rediscovery, authority renewal, uncertain-effect replay or lost
result reconstruction is introduced. Kernel and provider contracts remain
abstract. ADR-159, its existing companion and the decision register clarify
this distinction. Approval invalidation now emits a bounded safe diagnostic
with `stage=artifact_approval`, without private paths, rendering or exception
prose.

| Scenario | Expected / actual after fix | Evidence |
| --- | --- | --- |
| A completed MCP result outlives its invocation readiness while a file review is pending | Retained result remains releasable under current authority; same review remains prepared | Before/after disposable probe and new permanent regression |
| Another invocation uses that expired preparation | Rejected; original deadline is not renewed | New regression and existing exact-deadline test |
| Leaf or Agent-use grant is revoked, recipient acceptance is invalidated, or pinned observation is substituted | Result disclosure remains blocked | New permanent adversarial cases |
| Catalog changes, then returns to its earlier contents | Old source remains quarantined even in result-release mode after expiry | Extended real catalog change-back regression |
| Provider bytes arrived but settlement acknowledgement was lost | Closed custody stays unavailable; no replay or disclosure | New regression using the existing lost-acknowledgement fixture |
| OAuth source, final snapshot closure, or connection changes during materialization | Existing resource and fresh-read fences remain enforced | OAuth checks and saved-catalog conjunctive-read tests |
| Real Engine completes MCP and computer operations, then acquires an image after catalog expiry | Read and disclosure approvals survive delay; exact PNG reaches the model request and Run completes | Disposable combined actual-plugin HTTP rehearsal, one MCP call only |

Verification from the repository root:

```bash
PYTHONPATH=. .venv/bin/python /private/tmp/artifact-retained-mcp-20260926/probe.py
# Before fix: approval invalidated before its deadline; no repeated dispatch.
PYTHONPATH=. .venv/bin/python /private/tmp/artifact-retained-mcp-20260926/probe.py --fixed
# After fix: approval stays prepared; zero new durable events or dispatches.
.venv/bin/python -m unittest tests.integration.agents.artifact_approvals.test_approvals
# 19 passed, 14.059s.
.venv/bin/python -m unittest tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.connections.test_connection_lifecycle_boundaries
# 60 passed, 4.549s.
.venv/bin/python -m unittest tests.integration.agents.function_tools.execution.test_retained_result_lifetime tests.integration.extensions.authorization.catalog.test_saved_catalog_read
# 11 passed, 1 stale existing test-instrumentation assertion failed; 130.239s.
# All 7 new retained-result regressions passed in this run.
.venv/bin/python -m unittest tests.integration.extensions.authorization.catalog.test_saved_catalog_read
# 5 passed, 26.163s after correcting the existing instrumentation target.
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.profiles.test_remote_preparation.RemoteFunctionToolPreparationTests.test_expired_saved_lineage_uses_explicit_identical_refresh_without_extending_old_run
# 1 passed, 15.133s.
.venv/bin/python -m unittest tests.integration.agents.function_tool_preparation.profiles.test_remote_preparation.RemoteFunctionToolPreparationTests.test_changed_then_identical_catalog_never_revives_old_saved_lineage
# 1 passed, 15.393s.
.venv/bin/python -m unittest tests.integration.agents.function_tools.execution.test_oauth_remote_execution.OAuthRemoteToolExecutionTests.test_oauth_tool_releases_exact_access_token_and_only_admitted_result_reaches_model tests.integration.agents.function_tools.execution.test_oauth_remote_execution.OAuthRemoteToolExecutionTests.test_reflection_records_rejection_keeps_unknown_dispatch_and_blocks_generation
# 2 passed, 39.425s.
BRANESPACE_ARTIFACT_COMPUTER_PLUGIN_ROOT=/Users/ivansivak/dev/projects/branespace_plugins/agentic_computer_resource_local/plugins/provider.computer.local_macos BRANESPACE_ARTIFACT_ENGINE_PLUGIN_ROOT=/Users/ivansivak/dev/projects/branespace_plugins/agentic_engine .venv/bin/python /private/tmp/computer-artifact-mcp-png-expiry-20260926/rehearse.py
# 1 passed, 29.091s.
```

The integrated rehearsal normally installed and activated actual Engine
**0.3.26** and macOS computer provider **0.3.2** in a disposable home. It used a
loopback MCP server and a deterministic recording model. Only catalog-owned
clocks advanced; Run, grant and review clocks remained current. Each image
approval survived three polls and a 2.4-second delay. The captured PNG remained
immutable after overwriting its synthetic source. Evidence and exact sequence:
`/private/tmp/computer-artifact-mcp-png-expiry-20260926/VERIFICATION.md`.

Independent review found no material product authority defect. It identified
fault-injection targets that needed moving with the saved-catalog reader; those
tests now target the new owner and assert reader counts to avoid vacuous checks.
The reader test also instrumented a private replay method already bypassed by
the HEAD snapshot-reading implementation. It now measures the public canonical
authorization read, retaining the two distinct snapshots and closed-reader
assertions; no production read or authority check was relaxed.
An existing preparation test also expected the wrong exception type; restoring
the original HEAD method in a disposable process reproduced that mismatch
before correcting the assertion. Detailed probe, baseline and focused test
records: `/private/tmp/artifact-retained-mcp-20260926/VERIFICATION.md`.
Initial sandboxed loopback attempts failed during fixture setup with
`PermissionError`, before exercising the behavior; the final run uses approved
disposable loopback access.

Ruff check, formatting, diff checks and the 14-file/11-directory structural
review pass. No live home, personal image, active release or running service was
changed, and no paid model call was made. Test clients, fixture servers and
computer supervisors are cleaned up. This Core-only correction requires a Core
restart to become active; the old failed Run is not replayed. Real Cloudflare
and OpenAI image recognition were not exercised. No exhaustive suite, release
artifact rebuild, repinning or release qualification was performed.

### 2026-09-26 — SQLite admission contention reported as indexing failure

R&D scope: the user confirmed that the local image reached OpenAI and was
correctly recognized, then supplied the newly added maintenance diagnostics for
Job `30dfad5f-c9b9-43a6-beed-017db508fa77`. Both reported `operation=None`.
The drive trace ended at the coordination store's operation-opening
`UPDATE ... RETURNING`; the acquisition trace ended at `BEGIN IMMEDIATE`,
before entering the transaction body. These identify SQLite failures before
provider dispatch. The original logs did not retain a SQLite result code, so
they cannot conclusively identify contention or the competing lock holder.

Read-only inspection through existing data-layer stores found the Job completed,
with no in-flight operation and complete coverage through all 42 target
revisions. Its coordination record was invalidated after completion; that is
not evidence of failed vectorization. Content-free live evidence:
`/private/tmp/branespace-indexing-sqlite-20260926.json`.

Two independent real SQLite connections reproduced both failing paths. A held
writer prevented admission; Core dispatched no indexing operation but returned
the generic retry reason, which published an `indexing_failed` incident. With
the fix, proven unchanged admission returns
`relevance.maintenance.database_busy`, defers indexing to a subsequent worker
poll, and sets `more_work=False` to avoid an immediate retry loop.
This neither creates nor clears an operational failure. Existing incidents
still require the established exact recovery proof.

The data layer recognizes only closed, native SQLite contention codes around
two explicitly opted-in host admission bodies. It also requires no active
transaction on entry or exit and no row changes. The application catches the
typed result only at acquisition and operation opening. Provider invocation,
receipt settlement, planning failures, changed rows, other database errors,
and uncertain COMMIT/ROLLBACK outcomes retain their original failure/recovery
behavior. Global unit-of-work semantics, permissions, plugin algorithms,
SQLite journal mode and lock timeouts are unchanged. This implements existing
ADR-161 and ADR-167 distinctions; it introduces no new kernel contract.

Unexpected database failures now retain validated SQLite code/name metadata in
the data-layer exception and safe maintenance logs. Names come from a closed
constant map, never exception prose, SQL, file paths or arbitrary plugin types.
Unknown codes and lookalike/custom exception attributes remain unavailable.

| Scenario | Expected / actual after fix | Evidence |
| --- | --- | --- |
| Another writer blocks acquisition or operation opening | Wait without provider dispatch, an in-flight operation, or a new failure observation; promote after release | Real SQLite regressions and actual-plugin rehearsal |
| A reader prevents autocommit admission from completing | Classify waiting only when no row changed and no transaction remains | Real SQLite held-reader regression |
| Permission is revoked after waiting | Recheck authority and refuse dispatch | Regression |
| An unresolved operation already exists when acquisition waits | Preserve the exact incident and operation; recover its receipt without redispatch | Regression |
| Planner/provider raises the same marker, a nonbusy database error occurs, or rows changed | Preserve ordinary failure or uncertain-operation handling | Adversarial regressions |
| COMMIT or ROLLBACK acknowledgement is lost | Preserve `TransactionOutcomeUnknownError`; no safe-wait classification | Adversarial regression |
| Actual plugins undergo restart, revoke/regrant, release/settings/dimension changes and partial rebuild | Preserve generation isolation, exact recovery and historical records | Complete disposable rehearsal |
| Sixteen HTTP turn submissions overlap actual-plugin maintenance | Finish indexing with no unresolved failure episodes | Disposable HTTP rehearsal |

Focused verification, executed from the repository root:

```bash
.venv/bin/python -m unittest \
  tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_session_failure_metadata_accepts_only_native_closed_sqlite_codes \
  tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_non_sqlite_lookalikes_and_uncertain_transactions_are_not_classified \
  tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_native_contention_code_survives_session_translation \
  tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_database_diagnostic_prints_only_validated_backend_codes \
  tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_worker_diagnostic_preserves_uncertainty_and_excludes_private_errors \
  tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_missing_selection_record_is_diagnosed_even_when_logging_fails
# 6 passed, 13.299s.
.venv/bin/python -m unittest \
  tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_session_factory_translates_open_and_use_failures \
  tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_session_factory_closes_the_owned_connection \
  tests.integration.substrate.persistence.test_sqlite_unit_of_work.SQLiteUnitOfWorkTests.test_begin_failure_is_not_reported_as_commit_uncertainty \
  tests.integration.substrate.persistence.test_sqlite_unit_of_work.SQLiteUnitOfWorkTests.test_nested_transaction_is_rejected_before_begin_dispatch \
  tests.integration.substrate.persistence.test_sqlite_unit_of_work.SQLiteUnitOfWorkTests.test_commit_acknowledgement_loss_is_typed_and_never_rolled_back
# 5 passed, 0.006s.
.venv/bin/python -m unittest \
  tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_session_failure_metadata_accepts_only_native_closed_sqlite_codes \
  tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_non_sqlite_lookalikes_and_uncertain_transactions_are_not_classified \
  tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_native_contention_code_survives_session_translation \
  tests.integration.substrate.persistence.test_sqlite_unit_of_work \
  tests.architecture.repository.test_accepted_operational_failure_adr \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces
# 23 passed, 5.801s; includes a metadata retest after the portability adjustment.
.venv/bin/python -m unittest \
  tests.integration.relevance.maintenance.test_database_contention \
  tests.integration.relevance.maintenance.test_service \
  tests.integration.relevance.maintenance.test_authorization
# 28 passed, 282.392s, including 8 new contention/adversarial regressions.
```

Final integrated commands, executed from the repository root:

```bash
/usr/bin/time -p .venv/bin/python -u -c \
  'import runpy; runpy.run_path("/private/tmp/branespace-index-held-writer-rehearsal-20260926.py", run_name="__main__")' \
  --plugin-root /Users/ivansivak/dev/projects/branespace_plugins \
  --work-dir /private/tmp/branespace-index-held-writer-final-20260926-c49df \
  > /private/tmp/branespace-index-held-writer-final-20260926-c49df.log 2>&1
# Exit 0, 76.29s; both contention cases and complete lifecycle passed;
# 15 deterministic embedding calls.
/usr/bin/time -p .venv/bin/python -u \
  /private/tmp/branespace-index-concurrent-http-held-final-c49df.py \
  > /private/tmp/branespace-index-concurrent-http-held-final-c49df.log 2>&1
# Exit 0, 6.44s; 16 submissions, promoted index, zero unresolved failures.
```

The rehearsal uses normally installed/enabled/activated LocalVector, CRM and
Conversations plugins with a deterministic embedding fixture. It requires a
fresh work directory when repeated. The first wrapper launch failed before
fixture creation because executing a `/private/tmp` script directly omitted
the repository import path; the recorded `runpy` launcher corrected that setup
error. No release artifact, compatibility lock or canonical evidence was built.
All owned processes exited; writer connections, clients and thread pools were
closed. No live home, active release, service or permissions were changed, and
no paid model call was made.

Independent review found no material safety defect. Ruff and format checks
passed for all ten affected backend/test files. The engineering skill's default
read-only structure checker passed for the seven affected source/test directory
scopes: SQLite transactions, database and relevance/projections; application
relevance/maintenance; and integration relevance/maintenance, integration
substrate/operational_failures and system substrate/persistence. The largest
changed production module has 982 lines; maintenance retains 15 immediate
entries. `git diff --check` passed. These are focused R&D checks; no exhaustive
suite or release qualification was run.

Remaining uncertainty: this proves and fixes a concrete false-failure path
matching both reported sites, not the exact SQLite code or lock holder in the
original incident. The new diagnostics distinguish future database failures.
It does not claim exhaustive indexing reliability or erase historical evidence.
Contention during later checkpoint, coalescing or promotion writes is outside
this admission-only change; those paths retain their existing evidence and
recovery behavior. No competing lock holder was demonstrated in the live home.

### 2026-09-26 — Concurrency investigation: sixteen active Agents and background work

R&D target, explicitly selected by the owner: one local Core should support
**16 active Agents plus background jobs**. Investigation uses disposable homes,
synthetic content and deterministic providers. No live Core, settings, releases,
permissions or database journal mode may change as part of these probes.

Evidence correction: the earlier sixteen-submission HTTP probes ran **one
sequential submitting client alongside maintenance** and disabled the ordinary
session execution worker. They establish overlapping admission and indexing,
not sixteen concurrent writers or sixteen active model calls. Their TestClient
was not entered as a persistent context, so they also do not establish the
responsiveness of one shared Core event loop. Those distinctions are required
for the new workload measurements.

Bounded coverage matrix:

| Scenario | Required observations | Scope / limit |
| --- | --- | --- |
| 1, 4, 8 and 16 concurrent HTTP clients with indexing and status/profile reads | Request counts/statuses, acquisition wait, transaction duration, request latency distribution, loop responsiveness and index progress | One persistent ASGI loop; distinguish HTTP admission from executing Runs |
| Sixteen actual function-tool Runs held at a deterministic model boundary | Sixteen distinct canonical Run/Move identities and simultaneous provider entries; responsive reads and cancellation | Real installed Engine, synthetic model; no paid calls |
| Excess admission | Defined rejection or supported queuing without dispatch or ambiguous replay | Existing per-path capacity, not an invented global queue |
| Profile authorization with Memory model metadata lookup | Another writer remains available during provider metadata resolution; exact settings/revision changes still reject grant mutation | Reproduce first, then preserve the authoritative transaction checks |
| Existing read/publication and unknown-effect fences | No lost content, weakened authority, repeated uncertain effects or falsely cleared incident | Focused regressions and integrated disposable recovery |
| WAL feasibility | Exact runtime, sidecar/snapshot/migration/exclusion assumptions and supported upgrade prerequisites | Read-only evaluation; no journal change or qualification |

Initial WAL finding: the project Python 3.14.5 links SQLite 3.50.4, source ID
`2025-07-30 19:33:53 4d8adfb30e03f9cf27f800a2c1ba3c48fb4ca1b08b0f5ed59a4d5ecbf45e20a3`.
This predates the documented WAL-reset fix (3.51.3 and later, or named fixed
backports including 3.50.7). Current DELETE mode avoids that particular WAL
issue. A runtime upgrade is a prerequisite for a meaningful WAL rollout
candidate. [SQLite disclosure](https://sqlite.org/wal.html#walreset).
The existing private-provider databases, active-generation exclusion files and
stopped-node snapshots also rely explicitly on DELETE behavior. A global
constant flip is not a compatible migration. Detailed read-only feasibility
review: `/private/tmp/branespace-wal-feasibility-20260926.md`.

Admission/indexing baseline: normally installed LocalVector, CRM and
Conversations plugins; deterministic embedding with an explicit overlap barrier;
one context-entered ASGI client and shared event loop. Each fresh home had 100
historical submitted turns plus one pending indexing input. Each level created
64 sessions and submitted 64 new turns while four readers inspected status,
profiles, permissions and ping. All 256 submissions were accepted, both indexes
became ready, and each level ended with zero unresolved failures. These turns
exercise durable admission, **not** the execution of 256 Agents.

| Simultaneous submitting clients | Submit p95 / maximum | Writer acquisition p95 / maximum | Longest measured writer hold | Event-loop lag p95 / maximum |
| --- | --- | --- | --- | --- |
| 1 | 72 / 81 ms | 0.4 / 27 ms | 58 ms | 1.3 / 3.4 ms |
| 4 | 287 / 1,450 ms | 150 / 1,382 ms | 64 ms | 1.5 / 5.9 ms |
| 8 | 418 / 1,440 ms | 564 / 1,689 ms | 95 ms | 1.9 / 4.6 ms |
| 16 | 1,248 / 2,586 ms | 1,589 / 3,663 ms | 99 ms | 1.3 / 3.7 ms |

Each submit distribution has 64 samples; transaction measurements have 134–136
samples. Instrumentation covers explicit SQLiteUnitOfWork scopes, not every
autocommit write. At sixteen clients, session creation p95 was 1,969 ms and its
maximum was 3,839 ms. Profile reads p95 were 183 ms (37 samples), status 94 ms
(42 samples), and permissions 96 ms (43 samples). Long writer-admission tails
are measurable even though individual transactions are short and the event
loop stays responsive. This is evidence for reducing avoidable work under the
writer, not evidence that SQLite is incapable of the requested active-Agent
count or that a different journal would remove writer serialization.

Measurement files are
`/private/tmp/branespace-http-concurrency-history1-20260926-3147/results.json`
and `/private/tmp/branespace-http-concurrency-history{4,8,16}-20260926-5db1/results.json`.
The levels ran serially on this development Mac with 18 logical CPUs. They are
bounded in-process HTTP measurements, excluding TCP, browser rendering, real
model latency, a large production corpus and a sustained-load qualification.

The actual-Run baseline then admitted sixteen real Engine Runs with distinct
canonical running model Moves and sixteen simultaneously entered deterministic
provider calls. A seventeenth request returned 503 before accepting a turn or
entering a provider. One signed loopback MCP operation completed exactly once;
fifteen Runs completed with their own exact synthetic results. Cancelling the
remaining Run while its provider was in flight preserved `outcome_unknown`,
rather than proving that the dispatched call never happened. The probe's
original cancelled-only assertion was too strong at that boundary; its exit 1
is retained in `/private/tmp/branespace-active16-20260926/baseline16/result.json`.
Admission took 3.760–7.833 seconds; all sixteen model calls had entered by
22.735 seconds. Reads measured after that preparation phase took 3–8 ms; these
small samples do not establish responsiveness during startup.

**Combined scenario failed before correction.** With actual Engine Runs,
LocalVector indexing and regular permission/status/profile reads in the same
home and runtime, fifteen of sixteen initial submissions were accepted. The
remaining request raised native `SQLITE_BUSY` at session submission's
`BEGIN IMMEDIATE`, after 5.182 seconds without acquiring the transaction.
Fifteen running model calls and one embedding were simultaneously in flight.
The failure is preserved in
`/private/tmp/branespace-active16-20260926/combined16/result.json` and its adjacent
log. No request was retried. The probe mistakenly tested a seventeenth request
after this failed admission; its acceptance used the free slot and is not an
overload failure or evidence that the capacity limit changed.

In that failed combined run, 285 transactions through the shared sequential
currentness wrapper held the writer for 18.764 seconds in aggregate (maximum
297 ms); submission transactions held it for another 3.634 seconds (maximum
786 ms). The wrapper hides its individual callers, so those totals alone do
not identify which currentness check should change. Maximum measured event-loop
lag was 27.8 ms. All eighteen observed owned child processes exited during
cleanup. This failure prevents claiming that the requested mixed sixteen-Agent
envelope is established by the successful admission-only tests.

Concrete independent fix: bound-Memory Profile authorization previously derived
child-model metadata once during preparation and twice more while holding the
Core writer, before and after grant mutation. The fixture's competing writer
could enter during the first callback, but received native lock contention in
the other two. Metadata providers can perform slow external inspection, so this
was an avoidable writer hold even though the original live incident's lock
holder remains unknown.

The application now retains that review's exact child metadata and validates
its existing runtime seals plus committed dependency changes inside the grant
transaction. It still checks before and after mutation. Recall/observe routes,
retention handlers/options/authority, embedding routes, child connections and
settings cannot be silently substituted; change-back invalidates the review.
No permission verdict or semantic-operation custody is cached. This implements
ADR-159's existing prepared-configuration decision; kernel contracts, plugin
algorithms, SQLite journaling and grant semantics are unchanged.

With an identical injected 200 ms metadata delay, the controlled writer-body
measurement fell from **784.765 ms to 38.398 ms**, excluding acquisition and
commit. Callback count fell from three (two holding the writer) to one (writer
available). Authorization elapsed time was 1,419.249 ms before and 831.472 ms
after; both created the same four exact scoped-grant events and passed the
fixture's no-effect checks. These are single controlled observations, not a
latency distribution or production forecast. Comparable evidence:
`/private/tmp/branespace-permission-writer-delay-before.json` and
`/private/tmp/branespace-permission-writer-delay-after-isolated.json`.
An earlier after-probe overlapped another fixture's setup and is retained
separately; it is not used for this timing comparison.

A second concrete fix addresses model boundaries in actual function-tool Runs.
The four-Agent attribution probe showed 2.490 seconds of aggregate writer hold
in model-boundary transactions. Those boundaries reconstructed provider options
even though the exact saved Profile already owned their validated configuration
and committed-change invalidation. Profile-backed calls now reuse that owner;
standalone model consumers retain their original reconstruction behavior.
The application still checks the exact consumer, mounted generation, loaded
route/handler, contract, binding and authority, followed by live grants and
Run/Move currentness. It does not cache permission verdicts or skip checks before
provider dispatch or private-response release.

The challenge pass caught an intermediate weakness: replacing a loaded handler
registration with an equal descriptor could evade the retained metadata snapshot,
which treats its loading generation as opaque. A failing regression preserved
that evidence. The final change retains the original callback-free loaded-route
comparison and exact handler identity while avoiding the options callback.
Tests also reject equal-but-foreign consumers, metadata mutation, committed
change-back, closed runtime and late permission revocation with no provider call.
Red/green evidence is in `/private/tmp/model-profile-currentness-{red,green}.log`
and `/private/tmp/model-profile-route-{red,green}.log`.

Focused verification commands, from the repository root:

```sh
.venv/bin/python -m unittest -v \
  tests.integration.agents.function_tool_preparation.profiles.test_grant_writer_scope
```

Eight passed in 127.898 seconds. A test-only contender connection was then
explicitly closed; its warning-sensitive rerun passed in the following batch:

```sh
.venv/bin/python -W error::ResourceWarning -m unittest -v \
  tests.integration.agents.function_tool_preparation.profiles.test_grant_writer_scope.FunctionToolGrantWriterScopeTests.test_metadata_callback_releases_writer_and_duplicate_revoke_need_no_callback \
  tests.integration.agents.function_tool_preparation.profiles.test_grant_review_resources \
  tests.integration.agents.runs.sequential.memory.test_child_authority \
  tests.integration.agents.function_tool_preparation.profiles.test_profile_grant_execution
```

Nineteen ran in 305.992 seconds: seventeen passed, one loopback bind was denied
by the execution sandbox, and one pre-existing typed-profile expectation failed.
The exact loopback case passed with narrowly approved loopback access:

```sh
.venv/bin/python -W error::ResourceWarning -m unittest -v \
  tests.integration.agents.function_tool_preparation.profiles.test_profile_grant_execution.FunctionToolProfileGrantExecutionTests.test_exact_profile_grants_are_consumed_by_model_mcp_and_model_moves
PYTHONPATH=. .venv/bin/python -W error::ResourceWarning \
  /private/tmp/branespace-permission-typed-baseline.py
```

The first command passed in 15.957 seconds. The second loaded both modified
production modules from original HEAD and reproduced the same typed-profile
failure in 15.303 seconds: its fixture now derives `TypedToolReadAuthorityScope`,
whereas the assertion still expects rejection. That unrelated expectation is
left unchanged. Memory authorization coverage is **25 of 26 distinct cases
passing**, with the remaining baseline failure explicitly retained.

```sh
.venv/bin/python -m unittest -v \
  tests.integration.agents.function_tool_preparation.profiles.test_profile_configuration
.venv/bin/python -m unittest -v \
  tests.integration.agents.function_tool_preparation.profiles.test_profile_configuration.FunctionToolProfileConfigurationTests.test_bound_model_rejects_replaced_mounted_route_before_any_move \
  tests.integration.agents.function_tool_preparation.profiles.test_profile_configuration.FunctionToolProfileConfigurationTests.test_bound_model_reuses_profile_metadata_through_two_actual_model_moves \
  tests.integration.agents.function_tools.execution.test_model_moves.FunctionToolModelMoveTests.test_stale_available_option_never_creates_a_move \
  tests.integration.agents.function_tools.execution.test_model_moves.FunctionToolModelMoveTests.test_real_mounted_model_completes_two_serial_moves_before_releasing_private_response
```

The module batch passed all twelve then-existing cases in 171.320 seconds. After
adding the handler-replacement regression and correcting that intermediate
weakness, the four-case follow-up passed in 58.781 seconds. Together these cover
fifteen distinct model/Profile cases; the second batch includes one repeated
successful two-Move case against the final implementation.

The comparable four-Agent after-rehearsal (`owner-fixed4`) passed its functional
checks, but this single sample did **not** demonstrate a latency improvement:
last model entry was 10.423 seconds versus 9.387 seconds before; the two model
transaction cohorts held the writer for 2.895 seconds versus 2.490 seconds.
The focused tests prove elimination of redundant callbacks, not an end-to-end
speedup. Independent review found no concrete safety defect. Cache-ineligible
Profile metadata retains its original reconstruction fallback; this change does
not promise callback-free validation for every possible Profile.

The following combined sixteen-Agent run (`fixed16`) still failed: thirteen
initial requests were accepted, three timed out before `BEGIN IMMEDIATE`.
The corrected probe skipped its overload attempt and cleaned up all owned
processes. The sixteen-Agent mixed target therefore remains unestablished by
these two metadata fixes. The next diagnostic examines writer overtaking using
the preserved acquisition intervals, before considering a bounded admission
scheduler. No timeout, transaction replay or durability setting was changed.

The saved failure intervals demonstrate overtaking: each failed submission
waited about 5.19 seconds while 37 recorded transactions held the writer for
about 4.98 seconds. Respectively 32, 27 and 25 transactions that began waiting
later acquired it first, across fourteen threads. Eleven context-selection
transactions ran back-to-back for 2.454 seconds; the later ten acquired within
0.109 ms while older submissions still waited. No model-Move transaction had
started before these failures. These are admission scheduling failures, not
evidence that the model reuse fix makes startup fast. Analysis:
`/private/tmp/branespace-active16-20260926/fixed16/writer-window-analysis.json`.
All sampled startup reads returned 200 and maximum ASGI heartbeat lag was
6.17 ms. SQLite's busy timeout sleeps and eventually returns busy; it does not
provide the application with a FIFO admission contract.
[SQLite busy timeout](https://www.sqlite.org/c3ref/busy_timeout.html).

An isolated real-SQLite diagnostic compared native admission with a disposable
FIFO wrapper. Sixteen threads each attempted five transactions, holding the
writer for 100 ms per transaction. All first requests waited behind the same
controlled initial writer. Native ordering was measured, not assumed to fail;
FIFO order was asserted from deterministic enrollment tickets.

```sh
PYTHONPATH=. .venv/bin/python \
  /private/tmp/branespace-sqlite-fifo-diagnostic-20260926.py \
  --work-dir /private/tmp/branespace-sqlite-fifo-results-20260926-a83f \
  --writers 16 --rounds 5 --hold-ms 100
```

Native admission committed 75/80 writes: five first requests returned
`SQLITE_BUSY`, and 71 acquisitions overtook older waiters. FIFO committed 80/80,
with zero errors or overtaking and exact ticket order. Wait p95/maximum changed
from 5.177/5.205 seconds to 1.593/1.703 seconds. Median wait increased from
0.053 ms to 1.584 seconds: fairness gives other queued writers a turn rather
than allowing one thread to repeatedly reacquire. Throughput was similar,
8.93 versus 9.21 commits/second. Durable event count equaled committed writes.
Both used the same five-second queue-plus-BEGIN budget; body/commit timeout was
restored immediately after BEGIN. All connections, workers and executors closed.
These measurements establish the scheduling mechanism in isolation, not yet
the actual-Agent target. The wrapper remains disposable evidence at this point.

The disposable wrapper then passed the same actual-Engine mixed workload:

```sh
.venv/bin/python /private/tmp/branespace-active16-20260926/fifo_rehearse.py \
  --count 16 --with-indexing --name fifo16-permitted
```

Exit 0: all sixteen accepted Runs had simultaneously entered distinct model
Moves, alongside one same-home LocalVector embedding call, with zero exits at
the held boundary. Fifteen completed with their exact session results; the
deliberately stopped in-flight model retained `outcome_unknown`, one call and no
published output or replay. One signed MCP invocation executed exactly once.
The seventeenth request returned 503 with no accepted turn or provider entry.
The index became ready, operational status was normal with zero issues, and
maintenance recorded zero failures. All 768 observed FIFO admissions followed
enrollment order; none expired or raised a SQLite error. Maximum UOW wait was
2.398 seconds. All twenty observed owned child PIDs exited; cleanup succeeded.
A prior launch was sandbox-blocked during fixture setup, before the workload,
and is retained separately; the successful trial used narrowly approved
disposable loopback access.

This is a reliability improvement, **not** proof of fast burst startup: the
last model call entered after 33.051 seconds. The prototype is not production
implementation evidence; the adapter implementation and its focused failure
tests must pass before the unwrapped integrated rehearsal. The ordering is
process-local and cooperative: direct SQL, migrations, provider-private
transactions and other processes still arbitrate through SQLite. It creates
no durable queue, changes no canonical events or permissions, and cannot make
SQLite execute simultaneous writers. Current Accepted persistence and effect
contracts remain unchanged; no new architecture decision is introduced.

Production correction: `data_layer/sqlite/transactions/write_queue.py` orders
cooperating file-backed `SQLiteUnitOfWork` admissions by canonical main filename.
It shares the connection's current busy-timeout budget between local waiting
and native BEGIN, including zero-wait callers, then restores the original
timeout before the transaction body and commit. SQLite remains the locking and
durability authority. No transaction body, commit, rollback or external effect
is retried. Independent homes have independent admission order; ambiguous
in-memory filenames and custom transaction participants retain native behavior.

Queue timeout has a distinct adapter-owned exception with no fabricated SQLite
error code. Only the existing opted-in host admission helper may turn that exact
type into deferred work, after proving no active transaction and no changed
rows. Same-thread reentry through another connection is a separate immediate
error. Idle entries and interrupted/expired waiters are removed, and forked
children initialize fresh process-local coordination.

Independent review and fault tests addressed two intermediate cleanup defects:
interruption just after enrollment could strand a ticket, and failed timeout
restoration could leave a reusable connection's reduced timeout installed or
mask the original transaction error. Enrollment now has one enclosing cleanup
boundary. A primary failure gets a bounded restoration attempt while retaining
its original BEGIN/commit/rollback classification. If restoration still fails,
the original error gains a fixed discard-connection diagnostic.
This remains transient adapter scheduling, not policy admission or durable Job
scheduling. No kernel, plugin algorithm, database schema or journal change is
part of the correction.

Final focused adapter verification on frozen production source:

```sh
.venv/bin/python -W error::ResourceWarning -m unittest -v \
  tests.integration.substrate.persistence.test_sqlite_write_queue \
  tests.integration.substrate.persistence.test_sqlite_unit_of_work \
  tests.integration.relevance.maintenance.test_database_contention
.venv/bin/python -W error::ResourceWarning -m unittest -v \
  tests.integration.agents.function_tool_preparation.profiles.test_grant_writer_scope.FunctionToolGrantWriterScopeTests.test_metadata_callback_releases_writer_and_duplicate_revoke_need_no_callback
.venv/bin/python -m unittest -v \
  tests.architecture.repository.test_import_and_core_boundaries
```

The first batch passed **39 tests in 15.254 seconds**: fifteen queue cases,
fifteen existing UOW cases and nine maintenance contention cases. Coverage
includes deterministic FIFO/no barging, independent files, in-memory fallback,
zero timeout, deadline exhaustion, reentry, interrupted enrollment/waiting,
external-process SQLite contention, fork reset, restoration failures, and
file-backed commit/rollback acknowledgement loss. The Memory interaction passed
in **17.372 seconds**. The import/SQLite/ownership boundary batch passed all
**35 tests in 32.626 seconds**. Logs are
`/private/tmp/branespace-fifo-final-focused-20260926.log` and
`/private/tmp/branespace-fifo-memory-regression-20260926.log`.
Tests assert idle queue state and join/reap their owned threads and subprocesses.
No exhaustive suite or release qualification was run.

Final **unwrapped production** integrated rehearsal:

```sh
.venv/bin/python /private/tmp/branespace-active16-20260926/rehearse.py \
  --count 16 --with-indexing --name production16
```

Exit 0. Sixteen actual Engine Runs held distinct running model Moves alongside
one background embedding call, with zero exited calls at the held observation.
Fifteen produced exactly their own expected session outputs; one deliberately
stopped, already-dispatched model retained uncertainty with one invocation and
no published output or replay. One exact approved MCP operation executed once.
The seventeenth request returned 503 before accepting a turn or invoking a
provider. Final indexing was `ready`, `needs_reindex=false`; operational status
was normal with zero unresolved issues, and maintenance reported eight attempts
with zero failures. Across 768 measured transaction attempts, there were no
SQLite or queue-timeout errors; two deliberately induced cancellation/currentness
refusals are retained separately. Maximum measured writer admission was 2.533 seconds.
All twenty observed owned child PIDs exited and cleanup succeeded.

Cleanup qualification: the denied fixture setup could have launched a computer
readiness supervisor before its loopback bind was denied. Its exact PID was
not captured, so historical reaping is not asserted. The worker's parent-loss
monitor polls every 50 ms and has a 31-second exit grace period. A final
authorized read-only PID/PPID/executable-name check found zero orphan Python
processes; no command arguments were inspected and no processes were killed.
Evidence: `/private/tmp/branespace-active16-20260926/orphan-python-check.json`.

Approval took 2.18 ms and Stop 255 ms, each a single sample. Startup read
requests all returned 200: maximum permission/status/Profile latency was
280/271/491 ms. Last model entry was **33.193 seconds** after the submission
barrier. Static source/import checks overlapped setup/startup after a test-slot
handoff race; this is functional evidence with descriptive timings, not a
controlled speedup comparison. The separate prototype also took about 33
seconds to reach all sixteen model calls. Queue fairness resolved admission
starvation in this scenario; repeated preparation/currentness work remains a measured
startup cost.

Evidence: `/private/tmp/branespace-active16-20260926/production16/result.json`
and `summary.json`; all eleven recorded production source hashes still matched
the current tree at closeout. The detailed command/failure history is in
`/private/tmp/branespace-active16-20260926/VERIFICATION.md`.

Static closeout: Ruff check and format check passed for the thirteen affected
backend, test and rehearsal files. The engineering skill's default read-only
structure checker passed eleven affected directories, including application
Memory/model/Run preparation and execution, SQLite transactions, associated
tests, `tools/development` and `docs/development`. Full `git diff --check`
passed. Structure output is retained at
`/private/tmp/branespace-concurrency-structure-checks-20260926.json`.

Remaining gaps and recommendation:

- The bounded sixteen-Agent-plus-indexing scenario now passes; sustained
  production capacity is not qualified. Large histories, aggressive tool loops,
  concurrent Memory observation and other background-job combinations, real
  provider variability, TCP/browser timing and long soaks remain unmeasured.
- Simultaneous cold startup remains slow. The next performance investigation
  should reduce demonstrated preparation/currentness work without weakening
  authority checks. No further latency claim follows from this single sample.
- Excess admission is safe before dispatch but still reports a generic 503;
  clearer capacity/recovery presentation is a separate unresolved UX gap.
- FIFO applies only to cooperating UOWs in one process; raw SQL, other processes
  and filename aliases do not gain a fairness guarantee. Long transactions and
  genuinely saturated write capacity can still exhaust the existing budget.
- Keep the current SQLite journal configuration for this fix. A global WAL flip
  is not a remedy for writer ordering and remains blocked by the runtime and
  recovery-contract prerequisites above. No datastore migration is justified
  by this bounded evidence alone.
- One neighboring typed-profile test has a separately reproduced baseline
  expectation failure, documented above. It was not concealed or changed here.

The live home, running services and active releases were left unchanged; no paid
model call was made. Core application changes load on its next normal restart.

### 2026-09-26 — Transient computer-approval read warning

R&D scope: the reported “Computer-operation approval unavailable” panel appeared
while an Agent was working and disappeared within seconds. The screenshot does
not identify the failed HTTP read or its underlying cause. Source and a failing
interaction reproduction establish the presentation defect: every active turn
polls for computer approvals; one `unavailable` result or query exception
immediately raised both the alert and approval attention, even without a known
pending operation. A subsequent `none` result removed them. Existing tests
explicitly expected this flash.

The Shell now gives an initially hidden approval-status read failure five
seconds to recover, while continuing read-only polling. This is a presentation
grace, not success, approval, a changed deadline or an effect retry. A separate
timer bounds the grace even if the next read stalls. Any successful `none` or
`pending` read resets it. Genuine pending approval and `outcome_unknown` remain
immediate. Failure to refresh an already displayed approval immediately removes
its actionable controls. Known decision uncertainty survives later generic read
failures and is never rewritten as “No decision was submitted”. Exact turn
changes, terminal truth and disposal clear the timer and old request; a late
decision response cannot alter a new turn's panel.

| Sequence | Expected and observed | Regression evidence |
| --- | --- | --- |
| Initial failed/unavailable read → `none` | No alert or attention flash; grace cancelled | Both variants pass |
| Continuous read failures for five seconds | Alert and attention appear, without actionable stale controls | Both failure variants pass |
| Failed read → next read hangs | Grace still expires; recovered pending operation becomes actionable immediately | Pass |
| Intermittent failures separated by `none` | Successful observation resets grace; unrelated failures do not accumulate | Pass |
| Pending operation → failed read | Controls disabled immediately | Pass |
| Unknown query/decision → generic read failures | Uncertainty stays visible; no automatic decision replay | Query and two decision-result variants pass |
| Terminal/disposal or next active turn | No stale timer/response changes the current projection | Focused lifecycle cases pass |

Before the correction, four new expectations failed specifically because the
initial panel was already visible; nineteen existing cases passed. Preserved at
`/private/tmp/computer-approval-transient-red.log`. Final focused commands, from
`shell/web`:

```sh
npm run test:interaction -- \
  src/modules/agentic/sessions/computerApproval.interaction.test.ts \
  src/modules/agentic/sessions/reconnection.interaction.test.ts \
  src/host/workspace/composition/ShellCompositionWorkspace.interaction.test.tsx \
  --reporter=dot
npm run typecheck
```

All **54 tests passed** across three files in **2.47 seconds**; TypeScript
checking passed. jsdom reported its existing unimplemented `window.scrollTo`
notice in workspace tests; no test failed. Logs:
`/private/tmp/computer-approval-boundary-green.log` and
`/private/tmp/computer-approval-typecheck.log`. The engineering structure check
passed the affected sessions directory (15 files, largest 949 lines), and
`git diff --check` passed. Independent source review found no remaining defect
in the grace, exact-turn fences or uncertainty preservation.

Disposable real-browser projection rehearsal: **eight scenarios passed** in
HeadlessChrome 153 using the actual `buildWorkspace` and
`ComputerApprovalController` modules, isolated Vite and deterministic query
fixtures. Both transient variants recorded zero visible-panel transitions and
zero raised-attention callbacks. Persistent failure became visible at about
5,003 ms; pending/unknown appeared immediately. Existing approval controls were
disabled on read failure and restored only after recovery. An uncertain fixture
decision was submitted exactly once. Old-turn timers and late failures did not
overwrite a new pending approval. Production source SHA-256 at verification:
`e438c57ba0545a2a74547fc170cdc2294ad3aaadddc5c4abd8df53c9f7663508`.

Evidence and exact commands are retained under
`/private/tmp/branespace-approval-browser-20260926/`: `result.json`,
`cleanup.json` and `VERIFICATION.md`. A failed first fixture assertion is
preserved: its observer incorrectly treated assigning `hidden=true` to an
already-hidden panel as a flash. The corrected observer reconstructs actual
hidden-to-visible transitions. Local browser-control socket restrictions were
resolved for the disposable fixture; no product change resulted. The owned
browser/server processes were closed, with zero surviving recorded PIDs.
This proves rendered behavior against controlled owner responses, not a new
Core/plugin compatibility or production-load qualification.

This changes only the Shell projection and its tests. Core approval contracts,
permissions and effect handling are unchanged. No live home or service was
modified or restarted, and no model call was made. Backend diagnosis of the
particular transient read remains unproven; release qualification was not run.

### 2026-09-27 — Conversation source release drift hidden as a retrieval error

R&D scope: after concurrent development work and a Core restart, the conversation
showed “Related conversations could not be checked” even after successful
reindexing. Read-only live inspection and one explicit GUI related-context
refresh established a fresh HTTP 503 before any new durable query operation.
The conversation index was generation 40, ready and complete through corpus
revision 45; its private provider metadata agreed. The selected conversation's
14 eligible messages were covered by that revision. No active indexing failure
or in-flight maintenance operation explained this warning.

The exact Conversations source release was no longer activated: the saved
`core.conversations` v0.2.5 manifest digest matched Git HEAD, while its current
same-version manifest had gained two channel-setup contract declarations from
other development work. All 13 other activated manifests and all 12 declared
runtime artifact revisions matched their saved identities. The Plugin Manager
independently showed Core Conversations as installed/enabled, Activated No,
Activation check Ready, with an Activate action. That action was inspected,
not executed. A successful rebuild of other eligible sources cannot restore
this omitted source or authorize changed release bytes.

A disposable reproduction installed, enabled and activated the actual inert
Conversations plugin, changed its manifest without changing the version, and
observed the source catalog change from one eligible source to zero. The real
paged HTTP endpoint returned a generic 503 without query or provider dispatch.
This is correct exact-release fencing with an incorrect recovery presentation.

The bounded correction gives confirmed absence of the required source its own
`relevance.source_unavailable` HTTP detail. The Shell presents an actionable
source-plugin warning and opens Plugins. Unreadable catalogs, unavailable
provider bindings and generic transport failures remain separate; no arbitrary
503 implies a plugin repair or permission request. No lifecycle, permission,
index, effect or kernel rule changes. Explicit activation may subsequently
require fresh source-bound permissions and indexing, as their owners report.

| Sequence | Expected behavior | Evidence / remaining limit |
| --- | --- | --- |
| Healthy index + same-version source manifest drift | Source is fenced before query dispatch; warning directs to Plugins | Live read-only state and disposable lifecycle reproduction agree |
| Missing source + explicit activation | Source becomes eligible again; current grants and bindings still govern querying | Real lifecycle exercised with deterministic admitted query binding; not proof that old live grants/index remain valid |
| Catalog read failure or unresolved provider | Generic availability failure, without falsely asserting source absence | Focused backend regression |
| Source unavailable → permissions required → successful read | Distinct recovery action at each state; warning clears only on actual success | Focused Shell regression and disposable browser rehearsal |
| Reindex success while source remains unavailable | Rebuild does not silently activate changed plugin bytes | Preserved exact-release invariant |

Separately, the live home's content-free `operational-status-unavailable`
marker exists, which withholds Operational status even with zero active failure
rows. Relevance queries do not read that marker. Its original unpublished
observation cannot be reconstructed from the marker, and there is currently no
operator recovery contract for establishing a new reporting baseline. It was
not deleted or cleared: a generic successful reindex cannot prove recovery of
an unrecorded failure. This remains a distinct recovery gap.

Sanitized read-only evidence is retained in
`/private/tmp/branespace-retrieval-readonly-20260926T2300Z.json` and
`/private/tmp/branespace-source-release-readonly-20260926T2302Z.json`.
The initial reproduction command was
`PYTHONPATH=. .venv/bin/python /private/tmp/branespace_conversations_manifest_drift_probe_20260927.py`.
No live home, active release, permission or service was changed by this
investigation. No paid model call, reset or release qualification was run.

Focused verification (repository root unless noted):

```sh
.venv/bin/python -m unittest tests.integration.relevance.context.test_message_workflow
# From shell/web:
npm run test:interaction -- \
  src/bridge/relevance/spatialSemanticNeighborhoodClient.test.ts \
  src/modules/agentic/semantic/neighborhood.test.ts \
  src/host/workspace/composition/WorkspaceIndexingRecovery.interaction.test.tsx \
  src/host/app/SurfaceHost.interaction.test.ts \
  src/modules/spatial/workspace/module.interaction.test.ts \
  src/modules/spatial/presentation/sourceNotice.test.ts
npm run typecheck
```

Backend: **4 passed in 14.403 seconds**. Shell: **111 passed across six files
in 2.82 seconds**; TypeScript passed. Shell logs are
`/private/tmp/branespace-source-unavailable-shell-final.log` and
`/private/tmp/branespace-source-unavailable-shell-typecheck.log`. Focused Ruff and
diff whitespace checks passed. Independent review found no authority, replay,
or lifecycle bypass; it prompted the final wording to say the source plugin is
“unavailable”, without inferring that every absent source is merely disabled.

The additional `.venv/bin/python -m unittest tests.architecture.http.test_surface_hygiene`
check ran six tests in 3.871 seconds: five passed; the mutating-route inventory
failed on existing `POST /notifications/{notification_id}/attention`. That route
is present in HEAD and unchanged by this slice; its missing allowlist entry was
not silently amended. An earlier backend baseline selection also exposed an
unrelated server-composition fixture missing `_MaintenanceLifecycle.service`.
Neither failure was represented as a passing gate.

This slice adds no files. Its affected source files stay below 1,000 lines;
the shared tree already has 17 immediate entries in
`shell/web/src/modules/agentic/semantic` and 16 in
`shell/web/src/modules/spatial/workspace`. These existing structure violations
were reported rather than excluded or repaired through an unrelated reorganization.

The disposable real-browser rehearsal passed **four cases** in Chrome 153:
the specific standard notice and Plugins navigation, no automatic reread on
ordinary snapshots, a pending explicit reread retaining the notice until a
valid successful response, and independent record permissions alongside source
absence. It used actual Shell controller/presentation modules with synthetic
owner responses; it did not connect to live Core or certify a full provider
deployment. Results, source hashes, screenshot, exact commands and cleanup are
under `/private/tmp/branespace-source-warning-browser-20260927/`. The first
fixture used an invalid `ready` response with zero nodes; the real validator
correctly rejected it. That fixture failure was preserved, then corrected to
the valid `empty` response without changing product code. All owned browser
and Vite processes from both attempts were stopped. The user's existing browser
tab remains open; temporary network observation was disabled.


## 2026-09-27 — transient related-record notices and unfinished query receipts (R&D)

User report: “Related records could not be checked / Try again” appeared often,
then disappeared without intervention. The user explicitly requested that
background recovery be allowed to settle before a generic warning appears.
This slice changes presentation stability and adds missing safe query diagnostics;
it does **not** claim that every underlying retrieval failure has been repaired.

Read-only live evidence at 08:32 UTC found current ready CRM, ERP and conversation
indexes, matching active source/provider releases, and exact active query grants.
Two query operations remained `in_flight` in the same runtime generation as later
successful queries. One separate query had a durable deadline/unknown outcome.
The warning was already absent when inspected, and the user confirmed recovery.
No failed browser response from the original incident was available. Reindexing
cannot establish the outcome of these separate retrieval operations.

| Scenario | Expected and actual result | Coverage/evidence | Remaining gap |
| --- | --- | --- | --- |
| Brief generic failure, then current success | No alert flash; passed with five-second grace | Chrome rehearsal; focused fake-timer regression | Grace establishes presentation stability, not the failure's cause |
| Unannounced old failure while replacement read runs | Keep quiet; preserve stale-data and action fences | Independent conversation/record tests; browser | No additional request or effect is authorized |
| Persistent generic failure and explicit retry | Show after five seconds, keep the same visible action while retry runs, clear on current success | Browser; integration tests | No automatic replay after an uncertain dispatched query |
| Permissions, source setup or indexing need action | Remain immediate, including beside an unrelated matured generic failure | Focused and integration tests | Exact underlying authority still required |
| Multiple source failures and conversation switch/disposal | Independent timers; old timers cannot revive a notice elsewhere | Focused tests and browser cleanup case | No unbounded cross-product claim |
| Healthy record lane plus failed Conversations lane | Retain records and show a source-specific partial notice; reproduced | `/private/tmp/branespace-record-lane-probe-20260927/result.log` | Does not reproduce the exact generic records error |
| Held SQLite writer prevents a query receipt commit | Preserve unfinished receipt and reporting uncertainty; no provider replay | Real disposable SQLite regression | Same-runtime route remains reserved; original live exception unknown |
| Query settlement diagnostic contains sensitive exception prose/types | Log only validated UUID, fixed stage, builtin families, Core-relative sites and validated database codes | Privacy, cause-chain and logger-failure regressions | Existing historical exceptions cannot be reconstructed |

Concrete backend mechanism: query receipt and operational observation share one
transaction. If that transaction fails, the current code keeps the operation
unfinished. Its unique active-route reservation blocks another query; runtime
recovery handles prior generations only. The disposable contention probe proves
this mechanism, but does not prove SQLite contention caused the live incident.
The new `relevance_query_settlement_failure` diagnostic prevents another silent
loss of that evidence. No receipt retry owner, authority relaxation, effect replay,
marker deletion, or resolution of an unknown outcome was introduced.

Nearby embedding start/terminal metadata showed completed calls, but lacks parent
query correlation. It cannot establish model latency as the cause. A separate
implicit-local authority-list omission was reproduced; installed CRM/ERP sources
use explicit authority, so that unsupported inference was rejected as an
explanation of this incident. Both gaps remain recorded for focused follow-up.

Sanitized evidence:
- `/private/tmp/branespace-record-query-readonly-20260927T0832Z.json`
- `/private/tmp/branespace-query-child-timing-readonly-20260927.json`
- `/private/tmp/branespace-query-settlement-contention-probe.py`
- `/private/tmp/branespace-record-warning-audit-20260927/result.log`

Final focused verification, repository root unless noted:

```sh
.venv/bin/python -W error::ResourceWarning -m unittest -v tests.integration.substrate.operational_failures.test_query_settlement
.venv/bin/python -W error::ResourceWarning -m unittest -v \
  tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_database_diagnostic_prints_only_validated_backend_codes \
  tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_maintenance_diagnostics_follow_cause_without_leaking_plugin_type_or_paths
# From shell/web:
npm run test:interaction -- \
  src/modules/spatial/presentation/sourceNotice.test.ts \
  src/modules/spatial/presentation/perspective.test.ts \
  src/modules/spatial/workspace/module.interaction.test.ts \
  src/modules/spatial/workspace/spatialNavigation.interaction.test.ts \
  src/modules/spatial/records/domainRecordSpatial.integration.test.ts \
  src/host/workspace/composition/WorkspaceIndexingRecovery.interaction.test.tsx
npm run typecheck
```

Backend **12 + 2 passed** (161.445s and 13.582s); final Shell **57 passed across
six files** (5.06s), TypeScript passed. Focused Ruff/format and whitespace checks
passed. The existing jsdom `scrollTo` notice did not fail an assertion. Exact logs
are `/private/tmp/branespace-query-settlement-tests-20260927.log`,
`/private/tmp/branespace-query-diagnostics-shared-tests-20260927.log`,
`/private/tmp/branespace-record-warning-final-tests-20260927.log` and
`/private/tmp/branespace-semantic-warning-grace-typecheck-final.log`.

The final disposable Chrome 153 rehearsal passed **6/6** cases with zero retry
callbacks. It used real production presentation code and synthetic owner states,
not a provider or release-qualification rehearsal. Commands, fixture and results
are under `/private/tmp/branespace-record-warning-browser-20260927/`. Its new
browser tab was closed and its exact Vite PID 85284 terminated; process session
confirmed exit143. Live passive network observation was disabled, and the user's
page and servers remained open. No home mutation, grant, plugin activation,
reindex, paid model call or release artifact was performed.

This slice adds no repository files. Affected source stays below 1,000 lines;
presentation has 15 entries, query 11 and maintenance 15. The existing spatial
workspace directory has 16 entries; it was not expanded or silently exempted.
Current shared-tree changes from other threads were preserved.

## 2026-09-27 — same-runtime query receipt recovery (R&D)

Follow-up: the earlier warning-grace change deliberately left the reproduced
unfinished-query recovery gap open. This slice repairs that mechanism. It does
not establish which exception caused the earlier live incident, and it does not
claim to reconstruct evidence already lost by a previous Core process.

The query owner now reserves bounded receipt custody before durable creation or
dispatch. If terminal receipt/observation persistence fails, it retains the first
observed outcome and retries only that local atomic transaction. The continuation
contains operation identity, provider identity and completion flags/codes, not
query material, provider responses, captured failure revisions or currentness
callbacks. It cannot invoke a provider. Retried receipts do not assert current
availability or resolve a failure from stale evidence. Exact durable terminal
truth wins after a lost commit acknowledgement.

Production relevance composition starts/stops the receipt worker with its
maintenance owner. Admission is bounded to 256 retained/active operations;
exhaustion rejects before a new operation is created. Recovery batches are at
most four receipts. Failed entries rotate so one damaged receipt cannot starve
unrelated work; background failure backoff is capped at 30 seconds. Shutdown
closes admission, preserves pending evidence and reports an unfinished join.
No schema, kernel policy, plugin implementation or permission was changed.

| Scenario | Expected and actual result | Focused evidence | Remaining limit |
| --- | --- | --- | --- |
| SQLite writer prevents settlement; writer later releases | Same receipt commits and route becomes reusable, without provider replay | Real disposable SQLite held-writer test | Does not prove contention caused the prior live incident |
| First retained outcome is unknown; late success arrives | Unknown persists with its exact failure observation | Durable state and observation assertions | No automatic replay or success inference |
| Commit succeeds but acknowledgement is lost | Read existing terminal receipt; do not publish twice | Fault at transaction return | Existing canonical result remains authoritative |
| Availability changes before deferred receipt write | Save outcome without stale availability proof or incident resolution | Exact prior failure and marker assertions | A later independently authorized current query supplies new availability evidence |
| Missing or foreign receipt | Retain custody and reporting uncertainty | Identity and absence tests | No arbitrary rebinding |
| Capacity full or creation fails | No new database insert/dispatch when full; creation failure releases its slot | Production admission and queue tests | Persistent unrecoverable work eventually applies backpressure |
| Concurrent drain, repeated failure, worker stop | One claim per receipt; failed item cannot starve others; bounded shutdown reports unfinished work | Controlled events and joined fixture threads | Process loss falls back to existing conservative prior-runtime recovery |
| HTTP status read or Core lifecycle | Status does no recovery; composition owns worker startup/rollback/shutdown | HTTP admission and real composition tests | Reporting completeness is separate from query route availability |

**Separate unresolved reporting gap:** the existing
`operational-status-unavailable` marker contains no owner/receipt identity. It
may also represent unrelated lost observations. This change neither deletes it
nor claims Normal status solely because one receipt recovered. Its safe automatic
reconciliation remains open. Old in-flight rows whose completion evidence was
already discarded cannot be upgraded by this new in-memory continuation; existing
restart handling remains conservative. The change is implemented in source, not
applied to the user's running Core.

Focused verification (repository root):

```sh
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_query_settlement
.venv/bin/python -m unittest tests.integration.relevance.runtime.test_server_composition tests.unit.app.services.relevance.test_production
.venv/bin/python -m unittest tests.integration.relevance.runtime.test_server_composition.ProductionRelevanceServerCompositionTests.test_healthy_boot_shares_one_production_composition_and_secret_vault
.venv/bin/python -W error::ResourceWarning -m unittest -v tests.integration.relevance.maintenance.test_indexing_attention_http.IndexingAttentionHttpTests.test_occupied_query_route_is_retryable_only_before_dispatch
.venv/bin/python -m unittest -v tests.architecture.application.test_app_service_package_layout tests.architecture.repository.test_accepted_operational_failure_adr
.venv/bin/python -m unittest -v tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
```

Final settlement suite: **31 passed, 275.874s**. Composition/lifecycle: **17
distinct tests verified** (16 passed initially; one stale expected default-root
fixture was corrected and its single rerun passed in 14.166s). HTTP admission:
**1 passed, 13.943s**. ADR-167 checks: **3 passed**. Ruff, formatting and scoped
whitespace checks passed for the changed implementation/tests.

The broader package-layout check is still blocked by an unrelated stale
`governance/connections/catalog/saved_observations.py` inventory entry. The
repository architecture-policy check reported existing/unrelated Shell directory
and file-size violations in agentic artifacts/semantic and spatial workspace,
scene renderer and conversation code. They were not silently exempted or repaired
in this slice. The relevance package's exact inventory was checked separately
against the same test declaration and passed; its new recovery module is within
the existing query owner. No affected source exceeds 1,000 lines.

Logs: `/private/tmp/branespace-query-settlement-recovery-final-20260927.log`,
`/private/tmp/relevance-receipt-worker-lifecycle-20260927.log`,
`/private/tmp/relevance-receipt-worker-server-20260927.log`,
`/private/tmp/branespace-query-receipt-admission-20260927.log`,
`/private/tmp/branespace-query-receipt-architecture-20260927.log`, and
`/private/tmp/branespace-query-receipt-boundaries-20260927.log`.

Disposable integrated verification was attempted only after these focused checks
passed. It is **blocked, not passed**. The first full real-plugin rehearsal
reached normal lifecycle/settings, then encountered a temporary missing scoring
module while another thread was adding it. Imports subsequently passed. A fresh
second home then rejected CRM 0.6.0's old query-contract reference. Inert
discovery established unchanged plugin bytes and a changed Core contract.
The attempted narrower Conversations/LocalVector workflow also stopped at
maintenance readiness: HTTP 200 with `relevance.maintenance.route_unavailable`,
before an authorization digest, query dispatch or receipt fault injection.

Current Core expects query contract
`sha256:5d33a2c6edb14239c1c714bb8f8f69e5f4d925a419b1482236c314f622364323`;
the actual LocalVector 0.1.3 and CRM 0.6.0 snapshots reference
`sha256:8eb345326571fa669fed6f2c7fc12a6bae2bb333453e53a21daed10397ebf078`.
No contract was rewritten to force compatibility. This is separate concurrent
scoring work, not evidence that receipt recovery failed. Real-plugin recovery
verification must resume with a compatible Core/plugin pairing.

Exact disposable command (three fresh setup attempts, earlier logs retained):

```sh
.venv/bin/python /private/tmp/branespace-query-receipt-recovery-20260927/rehearse.py > /private/tmp/branespace-query-receipt-recovery-20260927/run.log 2>&1
```

Fixture, hashes, initial failures, route inspection, cleanup and detailed limits
are in `/private/tmp/branespace-query-receipt-recovery-20260927/VERIFICATION.md`.
All driver commands exited; saved results report no remaining new threads. No
listening server, live-home mutation, user-service restart, actual model call,
release artifact or qualification run was performed. No 16-Agent throughput
claim follows from this receipt-specific slice.

## 2026-09-27 — Reader cosine threshold with explicit provider score evidence

R&D, user-requested display filter. Default cutoff **0.64**, real UIKit/Kobalte
Slider, `[-1, 1]` in 0.01 steps. User explicitly approved including cosine-scored
records and retaining records without cosine scores with a visible limitation.

Baseline: message edges carried the Local Vector cosine as a legacy numeric
geometry value, without generic metric evidence. Federated record edges carried
`1 / rank`, not cosine. Applying one numeric cutoff to both would mislabel the
record score and hide valid records. Feedback may change priority/order while
leaving raw cosine unchanged. The current plugin matches against the whole
conversation, so old greetings can still have a genuinely high score.

Owner boundaries: optional provider-authored `score.metric=cosine_similarity`,
canonical decimal value, exact ranking-space/score-semantics identities. Core
validates and preserves the descriptor; HTTP and the Shell project it separately
from ordinal salience. The accepted ADR-156 amendment and ADR-155/register
precedence record this bounded disclosure change. No score fusion, provider-name
heuristic, cross-model calibration, canonical-read bypass or permission change.
The inert steward contract and participating source references are coordinated;
no installed release, Registry snapshot, compatibility lock or release bundle
was changed.

| Scenario | Expected / actual | Evidence and regression | Limit |
| --- | --- | --- | --- |
| Inclusive cutoff and decimal precision | 0.64 visible; 0.63 and exact decimal just below 0.64 hidden | Predicate/interaction tests, real browser | Cutoff controls presentation, not semantic correctness |
| Messages and records mixed | Filter original declared cosine; ignore rank-derived geometry | Record layout regression, bridge tests, browser with 8 synthetic targets | No conversion of opaque scores |
| Missing or partial record contribution scores | Keep visible and show unscored count | Null/opaque/mixed contribution tests and browser | No inferred cosine for old providers |
| Several fully qualified providers | Keep if any cosine passes; preserve ordering | Predicate/record-layout tests | Scores are not averaged or calibrated across spaces |
| Slider changes and projection refresh | Local filtering; no query, card/control replacement or focus loss | Interaction tests and browser refresh of same projection | Ephemeral per-view preference; page reload returns to 0.64 |
| All loaded results filtered out | Keep slider and explicit Load more available | Empty-filter interaction test and browser | No automatic page drain; loaded set is not the complete corpus |
| Narrow then wide footer | Wrap controls then shrink to intrinsic height | Browser: 175.27px narrow -> 82.63px wide after `align-self:start` fix | Reader grid only, full 3D/ambient scene unchanged |
| Real provider feedback reranks | Raw cosine unchanged despite rank 2 -> 1 and priority >1 | Actual Local Vector maintenance/query -> Core federation -> ASGI HTTP fixture | Deterministic embedding inputs; no real model calls |
| Normal plugin lifecycle and authorized queries | Current Core/Local Vector/CRM install, enable, activate, settings, exact grants, promoted generations, message + record HTTP responses | Fresh disposable rehearsal passed in 23.74s; 2 message edges, 1 CRM record, 3 deterministic embeddings, 0 unresolved failures, 0 leaked threads | Does not qualify production or an already activated older release |

Focused commands (repository root):

```sh
npm --prefix shell/web run test:interaction -- src/contracts/relevance/scoreValidation.test.ts src/bridge/relevance/spatialSemanticNeighborhoodClient.test.ts src/bridge/relevance/relevanceSemanticRecordClient.test.ts
npm --prefix shell/web run test:interaction -- src/modules/spatial/workspace/validation.facts.test.ts src/modules/spatial/records/neighborhood.test.ts
npm --prefix shell/web run test:interaction -- src/modules/spatial/filtering src/modules/spatial/workspace/semanticCards.interaction.test.ts src/modules/spatial/workspace/spatial.css.test.ts
npm --prefix shell/web run test:interaction -- src/modules/spatial/filtering src/modules/spatial/workspace/spatial.css.test.ts
npm --prefix shell/web run typecheck
.venv/bin/python -m unittest tests.contract.relevance.test_score_metric tests.contract.relevance.test_relevance_query_v1 tests.integration.spatial.test_http_spatial_semantic_neighborhood_pages tests.integration.relevance.context.test_message_workflow tests.architecture.repository.test_accepted_semantic_snapshot_adr.AcceptedSemanticSnapshotAdrTests.test_cosine_presentation_amendment_retains_owner_and_ranking_boundaries
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_federation tests.integration.relevance.federation.test_http tests.integration.relevance.federation.test_score_details_http
.venv/bin/python -m unittest tests.contract.relevance.test_relevance_query_generic_exclusions
.venv/bin/python -m unittest tests.architecture.repository.test_accepted_semantic_snapshot_adr
.venv/bin/python -I -B /private/tmp/branespace-cosine-plugin-20260927/run-focused.py test_conversation_query test_conversation_ranking test_contract_and_registration test_projection_lifecycle.ProjectionLifecycleTests.test_exact_cosine_ranking_is_deterministic_and_contract_valid
.venv/bin/python -I -B /private/tmp/branespace-cosine-consumers-20260927/run-focused.py crm.simple
.venv/bin/python -I -B /private/tmp/branespace-cosine-consumers-20260927/run-focused.py erp.simple
.venv/bin/python -I -B /private/tmp/branespace-cosine-consumers-20260927/erp.simple/scripts/build_manifest.py --check
.venv/bin/python -I -B /private/tmp/branespace-cosine-plugin-20260927/integrated-http.py
.venv/bin/python /private/tmp/branespace-cosine-lifecycle-20260927/rehearse.py > /private/tmp/branespace-cosine-lifecycle-20260927/run.log 2>&1
```

Results in command order: Shell 102, 21, 36, then 28 passed (overlapping batches;
the final batch adds the record-layout regression). TypeScript passed. Backend
30, 31, 3, and 9 passed; Local Vector 20, CRM 19, ERP 19 passed; manifest source
check passed; both disposable integrations passed. Scoped Ruff/format and diff
checks passed. Initial reader-test failures were incorrect fixture expectations
(`target-*` vs actual `brane-target-*`), corrected before the successful rerun.
The new plugin regression first failed without metric metadata. The broader ADR
module exposed stale hardcoded next-number assertions and an already oversized
ADR-156; next-number checks now follow the register and duplicate nonnormative
prose was shortened without changing existing Decision text. The final ADR
module passed all nine checks; ADR-156 remains within its 300-line test budget.

Real browser verification used only the disposable port-5373 Vite fixture at
`/private/tmp/branespace-particle-feedback-20260925/threshold.html`. Verified
0.64/default, keyboard adjustment, partial/unknown record evidence, zero-result
recovery, explicit single page load, retained cutoff, light/dark skins and
narrow/wide layout. An initial fixture lacked two current SpatialCards callbacks;
correcting that disposable harness allowed the real card/layout/slider owners to
mount. No app defect was hidden. The tab was closed and its owned process 44163
stopped; no user service or home was touched.

Safe evidence: `/private/tmp/branespace-cosine-plugin-20260927/`,
`/private/tmp/branespace-cosine-lifecycle-20260927/VERIFICATION.md`, and
`/private/tmp/branespace-cosine-browser-20260927.log`. The current normal-lifecycle
pass resolves the source-pairing mismatch observed in the earlier receipt-work
rehearsal above; it does not rerun or establish that separate receipt fault proof.

Structural scope: the new filtering, score-contract/bridge and HTTP scoring
scopes pass the skill checker. Existing/concurrently modified presentation and
workspace directories have 16 entries each (no files added there by this slice).
The spatial parent still mixes its existing `text.ts` with subdirectories. The
closed schema-bearing steward manifest was already 1,554 lines and is now 1,558;
no exclusion or arbitrary schema split was added. These are reported limits,
not a claim of full repository structural compliance. Exhaustive suites and
release qualification were not run. Older installed releases remain unchanged
and require a compatible Core/steward/provider update through normal lifecycle
operations before their results expose qualified cosine evidence.

Challenge follow-up: a valid **opaque** message score (42 or -7) still failed the
legacy message geometry range and produced HTTP 503. An undeclared 0.64 was also
being used as though its geometry were cosine. The actual paged HTTP scenario
was reproduced before repair. Only explicit cosine now supplies that numeric
geometry; opaque/missing scores use neutral geometry 0 while retaining the target,
rank and original descriptor. This does not qualify their score for filtering.

```sh
.venv/bin/python -m unittest tests.integration.relevance.context.test_message_workflow tests.integration.spatial.test_http_spatial_semantic_neighborhood_pages
```

**11 passed in 15.597s**, plus scoped Ruff/diff checks. Red/green evidence is in
`/private/tmp/branespace-cosine-lifecycle-20260927/opaque-red.log` and
`opaque-green.md`.


Remote CRM/ERP compatibility: reviewed source patches were applied to the actual
sibling plugin repositories, including new forward migrations
`crm.simple/supabase/migrations/20260927095400_relevance_cosine_contract.sql` and
`erp.simple/supabase/migrations/20260927095401_relevance_cosine_contract.sql`.
They advance the exact contract and identify existing pgvector cosine values.
Exact before/after function-body digests fence the change; historical migrations,
source data, vector recipes, generations, ownership, ACLs and authority checks
remain unchanged. Manifest inventories, ERP generator, sealed SQL fixtures and
migration instructions were updated together.

```sh
.venv/bin/python -I -B /private/tmp/branespace-cosine-supabase-20260927/run-focused.py crm.simple
.venv/bin/python -I -B /private/tmp/branespace-cosine-supabase-20260927/run-focused.py erp.simple
.venv/bin/python -I -B /private/tmp/branespace-cosine-supabase-20260927/erp.simple/scripts/build_manifest.py --check
.venv/bin/python -I -B /private/tmp/branespace-cosine-supabase-20260927/run-migration-inventory.py crm.simple
.venv/bin/python -I -B /private/tmp/branespace-cosine-supabase-20260927/run-migration-inventory.py erp.simple
```

Results: 40 CRM and 37 ERP checks passed; ERP manifest generation check passed.
The final inventory/documentation follow-up passed 6 checks per plugin. The 77
preceding tests were not repeated for that inventory/documentation-only change.
Scoped Ruff/format checks and exact patch whitespace checks passed; final
`git diff --check` also passed in each of CRM, ERP and Local Vector repositories.
The source-copy tests inspect SQL and canonical sealed fixtures; **PostgreSQL
execution is unverified**. No local PostgreSQL tools/runtime or running Docker
daemon was available. No remote SQL, deployment or data mutation was attempted.
An unrelated broader CRM UI test needed excluded node_modules; it is not claimed
as passing by these focused source selections.

Sibling structural inventory also remains qualified: CRM manifest 1,859 -> 1,861
lines and ERP 3,057 -> 3,059 were already oversized. Historical SQL files remain
unchanged (CRM 1,759/2,332 lines, ERP 1,803/2,315). New migrations are 56 lines
and their directories now contain five migrations. Existing source/test root
counts remain above the skill limit (CRM 17/17, ERP 21/17). No new oversized
module or directory-count violation was introduced, and affected Python files
remain at most 770 lines. This is a scoped inventory, not whole-repository
structural conformance.

Final-source normal-lifecycle rerun, including the applied CRM compatibility
patch and opaque message-score correction:

```sh
.venv/bin/python /private/tmp/branespace-cosine-lifecycle-final-20260927/rehearse.py > /private/tmp/branespace-cosine-lifecycle-final-20260927/run.log 2>&1
npm --prefix shell/web run typecheck
```

**Passed, exit 0, 22.358 seconds**: two message edges, one CRM record, two ready
promoted sources, three deterministic embedding calls, zero real model calls and
zero unresolved operational failures. All clients/workers stopped with no new
threads remaining. TypeScript passed. ERP is covered by focused source/contract
checks, but was not installed in this bounded lifecycle workflow. Evidence:
`/private/tmp/branespace-cosine-lifecycle-final-20260927/VERIFICATION.md`.
The earlier evidence is preserved. Port 5373 is no longer listening.

Delivery is source-only. Live homes, active plugin releases, Registry publication,
user servers and remote databases remain untouched. Live use of qualified scores
requires compatible Core, steward, Local Vector and affected CRM/ERP releases
through their normal lifecycle; remote-authority installations additionally need
the explicitly provisioned forward migration. No exhaustive suite or release
qualification was run.

## 2026-09-27 — query reporting recovery finalization (R&D)

This continues the same-runtime receipt recovery slice above after the parallel
source changes settled. The previous Core/LocalVector/CRM contract mismatch is
resolved: inert discovery found 30 records, zero errors and zero conflicts;
current LocalVector 0.1.3, CRM 0.6.0, ERP 0.4.0 and Core Conversations 0.2.5
agree with the current query contract. The check includes actual cosine-score
implementation, not only matching manifest fingerprints. Evidence is retained in
`/private/tmp/branespace-query-receipt-recovery-20260927/recheck-current-contracts.json`.

The remaining defect was reporting custody: after a receipt transaction failed,
the same-runtime worker could save that receipt, but an anonymous global
reporting-failure marker still withheld Normal indefinitely. Such a marker cannot
prove which missing observation was recovered. Deleting it after any successful
query would conceal unrelated reporting losses.

The existing durable query operation now retains its exact provider identity
before dispatch (forward migration 0077). Its owner withholds reporting while a
terminal write is claimed or retained, and restores completeness after that
exact atomic receipt/observation write. Status compares owner revision tokens
around its SQLite snapshot, so a complete/incomplete/complete transition cannot
validate an older healthy snapshot. Reserved, still-executing queries alone do
not withhold reporting. No query, embedding call, or external effect is repeated
by this worker; delayed settlement never reuses stale availability proof.

Startup processes bounded pages of prior-runtime operations, atomically recording
conservative terminal outcomes and their exact operational observations. A lost
in-memory result becomes unknown, not reconstructed success. Review identified
and corrected an initial containment defect: failed reporting reconciliation
must not abort all Core startup. Ordinary Core services now start while query
dispatch and reporting remain fenced; the existing receipt worker retries only
local reconciliation with bounded backoff. ADR-167 was clarified in place; no
new kernel recovery engine, plugin coupling, public API or authority was added.

| Scenario | Expected behavior | Observed result and coverage |
| --- | --- | --- |
| Failed owned receipt save, then persistence recovers | Withhold complete status, retain exact result, save without replay, release the route | Focused reporting and held-writer regressions pass; claimed-before-retained window is fenced |
| Failed observation publication | Receipt and canonical observation commit together | Injection rolls both back; unknown observation appears exactly with its terminal receipt |
| Restart after lost process custody | Conservative unknown and original provider identity; no effect replay | Restart tests pass; later success cannot rewrite the old unknown |
| Reporting fails during startup | Unrelated Core work remains available; local recovery continues | Real receipt-worker test fails twice, succeeds on attempt three, invokes no provider/planner and stops cleanly |
| Status snapshot overlaps settlement | Never combine old healthy data with a newer completeness assertion | Revision-fence regression rejects the crossed snapshot |
| Missing/foreign identity or anonymous historical marker | No invented provider or automatic marker deletion | Identity, failed-marker persistence and legacy migration regressions pass |

Focused verification (disposable homes only):

```sh
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_query_settlement
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_query_reporting_recovery
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_query_reporting_recovery.QueryReportingRecoveryTests.test_startup_cannot_invent_missing_legacy_provider_identity
.venv/bin/python -m unittest -q tests.integration.relevance.federation.test_query_operations_sqlite
.venv/bin/python -m unittest tests.integration.relevance.runtime.test_server_composition tests.unit.app.services.relevance.test_production
npm --prefix shell/web run test:interaction -- src/host/operational/OperationalStatus.interaction.test.tsx src/bridge/operational/client.test.ts
.venv/bin/python -m unittest tests.architecture.repository.test_accepted_operational_failure_adr
```

Results: receipt regressions **31 passed in 255.058s**; reporting **eight passed**
and one test assertion initially expected an unwrapped OSError. Its corrected
typed-adapter exception/cause assertion **passed in 12.913s**, so all nine
reporting scenarios are verified. Storage/migration **15 passed in 39.474s**.
Lifecycle **18 passed in 40.374s** before the final startup containment correction;
six affected tests, including one new real-worker case, then **passed in
26.733s**. The exact selected commands and outputs are retained in
the following command and `/private/tmp/relevance-receipt-worker-startup-retry-20260927.log`:

```sh
.venv/bin/python -m unittest \
  tests.unit.app.services.relevance.test_production.ProductionRelevanceCompositionTests.test_prior_runtime_recovery_failure_keeps_workers_available_and_reporting_incomplete \
  tests.unit.app.services.relevance.test_production.ProductionRelevanceCompositionTests.test_receipt_worker_retries_failed_startup_reconciliation_without_provider_calls \
  tests.unit.app.services.relevance.test_production.ProductionRelevanceCompositionTests.test_maintenance_start_failure_stops_the_started_receipt_worker \
  tests.unit.app.services.relevance.test_production.ProductionRelevanceCompositionTests.test_receipt_start_failure_does_not_start_maintenance \
  tests.unit.app.services.relevance.test_production.ProductionRelevanceCompositionTests.test_shutdown_failure_does_not_skip_the_other_owned_worker \
  tests.integration.relevance.runtime.test_server_composition.ProductionRelevanceServerCompositionTests.test_healthy_boot_shares_one_production_composition_and_secret_vault
```

Web Shell operational projection/client **32 passed in 2.87s**, with jsdom's
existing unimplemented-scrollTo notices; ADR-167 **three checks passed**.

Four focused import/storage boundary checks passed in 6.063s (`test_sqlite_code_lives_only_in_data_layer`,
`test_kernel_does_not_import_concrete_layers`,
`test_data_layer_does_not_import_app_bootstrap_or_surfaces`, and
`test_http_surface_does_not_import_concrete_layers` in
`tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests`).
Scoped Ruff check and format check pass on all 16 changed Python source/test
files. The skill's structural checker passes the affected query, query store,
relevance migrations, operational endpoint and operational test directories;
changed large modules remain below 1,000 lines.

The wider explicit application-package inventory check remains unqualified:
after correcting stale entries for existing `catalog/saved_observations.py` and
session `projections/acquired_artifacts.py`, it reports unrelated
`governance/channel_setup` missing the generic `dtos.py` and `queries.py` or
`commands.py` convention. No exception or architecture rule was relaxed. The
previously recorded unrelated Shell structural violations were not repaired or
requalified by this slice.

The live dev home's anonymous reporting marker exists (read-only existence
check). It remains untouched. This patch cannot reconstruct historical missing
facts or authorize deleting that evidence. Applying migration 0077 to an existing
home requires stopping all processes using that home and running the existing
`branespace init --home ...` upgrade command before serving again; `serve` does
not silently migrate it. No live home, plugin release, permission, Registry,
user server, paid model or remote service was changed. Release qualification was
not run.

Final disposable integrated rehearsal **passed in 61.526s, exit 0**:

```sh
.venv/bin/python -u /private/tmp/branespace-query-reporting-final-20260927/full-baseline-rehearse.py > /private/tmp/branespace-query-reporting-final-20260927/run.log 2>&1
```

It ran the reusable real-plugin lifecycle workflow with Local Vector 0.1.3,
CRM 0.6.0 and Core Conversations 0.2.5, then injected one receipt publication
failure after an actual query handler completed. The actual Core TestClient
lifespan owned the recovery worker: pending receipt/status 503/no anonymous marker
became a durable successful receipt/status 200/Normal, with provider invocation
count unchanged at one and no additional embedding calls. A new explicit query
then succeeded, made the second provider invocation, and left the old receipt
unchanged. Delayed receipt recovery did not claim current availability proof.
The final query returned a valid empty result; nonempty ranking quality is not
claimed from that phase. The preceding complete lifecycle baseline made 15
offline fixture embedding calls and covered records, conversations, upgrades,
settings, exact grants, partial work, revocation, restart, explicit retirement,
dimension isolation, overlapping queries and plugin disablement.

The first attempt exposed the helper's non-lifespan TestClient startup gap.
Its failure evidence was preserved. A temporary reconciliation shim passed,
then the same four-line setup was moved into the reusable repository helper;
the final full run above verified that final placement without the shim.
No product source changed between the passing runs. The copied upgrade fixture
ends with synthetic Local Vector 0.1.4; no such live release was activated.
All owned workers and driver processes stopped; remaining new threads were empty.
Exact commands, source hashes, attempts, results and cleanup are recorded in
`/private/tmp/branespace-query-reporting-final-20260927/VERIFICATION.md` and
`result.json`. The updated helper passes Ruff check, compilation and diff check;
its pre-existing formatting differences outside the four added lines remain.

This closes the new-query receipt/reporting recovery path and its previously
blocked real-plugin verification. Historical anonymous reporting loss, the wider
package-layout failure described above, and release qualification remain outside
the passing claim. No exhaustive Cartesian product, production load guarantee,
fresh browser end-to-end test, or live-home recovery is claimed.

## 2026-09-27 — fresh development reset and current package inventories

User explicitly requested a fresh environment after stopping Registry, Core and
Web Shell, and authorized updating overly restrictive channel-related test
expectations. This is R&D reset support, not release qualification.

The failing check was a Core service-package inventory, not a third-party
library restriction. `channel_setup` has a cohesive service/profile/review/journal
layout; the test now records that exact supported layout instead of requiring
empty DTO/query modules. Five existing owner modules from completed concurrent
work were also missing from their inventories: domain-record `command_results`
and `tool_service`, remote-channel `readiness`, onboarding `plugin_readiness`,
and operational-failure `query`. Added only those exact filenames. No wildcard,
runtime dependency, plugin import exemption or persistence-boundary change.

| Scenario | Expected behavior | Actual result / evidence |
| --- | --- | --- |
| Channel setup package check | Recognize its cohesive layout and keep owner boundaries | Original missing-DTO/query failure reproduced; final focused checks pass |
| Stopped environment reset | Preserve old state privately and create a blank home | Three paths archived; normal initializer applied 77 migrations |
| Fresh onboarding | No inherited lifecycle, permissions or provider configuration | Doctor healthy; 31 valid source manifests, zero installed/enabled/activated/loaded plugins or active grants; onboarding `needs_setup`, no default models/connections |
| Fresh local Registry | Advertise reviewed current development releases | Four migrations, seven non-publishable snapshots imported; persisted versions and artifact hashes exactly match the reviewed catalog |
| Process cleanup | Leave user services stopped | Pre/post dry runs report zero service/worker processes and free ports 8774, 5173, 5179 |

Retired home, local Registry D1/R2 state and Shell Vite cache are preserved at
`/Users/ivansivak/Branespace-reset-archives/20260927T132757.001437Z`.
The archive and new `/Users/ivansivak/.branespace-dev` are mode 0700. The archive
manifest records the exact three moves. The old anonymous reporting marker and
failure history remain in the inactive archive; reset is not evidence that
their missing historical facts were reconstructed.

Exact focused verification, all exit 0:

```sh
.venv/bin/python -m unittest -v tests.architecture.application.test_app_service_package_layout tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
.venv/bin/ruff check tests/architecture/application/test_app_service_package_layout.py
.venv/bin/ruff format --check tests/architecture/application/test_app_service_package_layout.py
git diff --check
```

Result: **37 tests passed in 27.104s**. The focused structure check also passed
(four immediate entries; largest source 837 lines).

Reset and normal Core verification commands, all exit 0:

```sh
bash tools/development/stop-dev-services.sh --dry-run --ports 8774,5173,5179
.venv/bin/python -B /private/tmp/branespace-reset-20260927/reset.py
.venv/bin/python -B -m branespace init --home /Users/ivansivak/.branespace-dev
BRANESPACE_DEVELOPMENT_MODE=1 BRANESPACE_DEVELOPMENT_REGISTRY_URL=http://127.0.0.1:5179 .venv/bin/python -B -m branespace doctor --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
BRANESPACE_DEVELOPMENT_MODE=1 BRANESPACE_DEVELOPMENT_REGISTRY_URL=http://127.0.0.1:5179 .venv/bin/python -B -m branespace onboarding status --home /Users/ivansivak/.branespace-dev --plugin-source-root plugins --plugin-source-root ../branespace_plugins --plugin-source-root ../branespace_plugins/agentic_computer_resource_local/plugins
```

The initializer above was invoked once by the guarded reset script. Before any
move, that script refused symlinks, unexpected ownership or open reset paths.
The first sandboxed service inspection could not inspect processes; the
authorized host inspection then completed successfully before mutation.

From the sibling `branespace_web` directory, local-only import completed:

```sh
WRANGLER_SEND_METRICS=false CI=1 WRANGLER_LOG_PATH=/private/tmp/branespace-reset-20260927/registry-import.log node apps/registry/scripts/development-catalog.mjs import --core-root /Users/ivansivak/dev/projects/branespace --python /Users/ivansivak/dev/projects/branespace/.venv/bin/python --bundle /private/tmp/branespace-reset-20260927/registry-development-catalog --persist-to /Users/ivansivak/dev/projects/branespace_web/.wrangler/state/registry
```

Catalog preparation/check/integrity commands and all seven versions are recorded
in `/private/tmp/branespace-reset-20260927/registry-preparation-verification.md`.
The local D1 verification output is `imported-catalog.json` in that directory;
comparison confirmed all seven exact version/artifact pairs. This is an explicit
non-publishable development catalog, not production publication or compatibility
qualification. Source repositories and Ollama model storage were preserved.

Browser storage was left unchanged. Start the usual three servers and open the
new Core trusted launch URL in a fresh tab for onboarding. No model calls,
onboarding authorizations, full product suites or release gates were run. The
previous package-inventory limitation is closed by the focused checks above;
the user's fresh interactive test remains to be performed.

## 2026-09-27 — plugin rollover with an open conversation observer

The user reported Uvicorn's `Cancel 1 running task(s), timeout graceful shutdown
exceeded` and an ASGI `CancelledError` while changing Core Connection
Authorization after first-run onboarding. The replacement Core started. The
supplied trace does not identify its request route; it proves transport
cancellation during a planned runtime replacement, not a plugin implementation
exception or a failed installation receipt.

R&D found and reproduced an omitted shutdown participant: session SSE observers
did not consume the existing host `request_drain_signal`, although the corpus
revision long poll already did. An observer retaining an active snapshot could
outlive the one-second HTTP drain. The real Uvicorn regression reproduced the
same timeout, ASGI traceback and `CancelledError`, plus the client's incomplete
chunked response, before the fix. The stream now wakes on drain and closes with
normal EOF. It starts no follow-up read after observing drain and fabricates no
unavailable or terminal Agent event. Existing owner settlement, activity
admission, timeout and planned-exit classification remain unchanged.

The focused suite also exposed a pre-existing mismatch in sensitive-surface
middleware: actual task cancellation of a read became an HTTP 503. Actual
GET/HEAD task cancellation now propagates. Mutation acknowledgement handling
retains its conservative unknown-outcome response; tests verify both cancelled
policy writes still commit once and return `outcome_unknown`.

These are HTTP transport corrections under Accepted ADR-164's existing drain
contract and ADR-040's lifecycle admission. No kernel contract, permission,
plugin algorithm, durable Run state, or automatic effect retry was added.

| Scenario | Expected behavior | Observed result / regression |
| --- | --- | --- |
| Drain before snapshot, after snapshot, during polling or metadata read | Close observation without inventing completion or reading again | Five new focused SSE regressions pass |
| Ordinary completion and text-snapshot feature negotiation | Preserve terminal/activity delivery and bounded projection reads | Existing session activity/snapshot cases pass |
| Real supervised Uvicorn rollover with a held active observation | Deliver lifecycle fixture response once, clean SSE EOF, clean lifespan | Baseline fails in 2.708s; fixed scenario passes, including final composed run |
| Actual Core Connections 0.1.2 install/enable/activate/disable with two held reads per replacement | Exact lifecycle/readback, renewed generation and retained binding/listener | Normal real HTTP lifecycle passes with six drained reads and no timeout/cancellation trace |
| Completed-turn approval observation | Close presenters and stop browser polls | Read-only audit found terminal cleanup and existing terminal-wait coverage; no post-terminal leak demonstrated |
| Cancelled read versus cancelled write acknowledgement | Preserve cancellation versus uncertain-effect distinction | Existing read regression and both policy acknowledgement regressions pass |
| Cancelled lifecycle mutation | Settle once before rollover; rejected worker never requests it | Both focused cancellation regressions pass |

Focused commands and results:

```sh
.venv/bin/python -m unittest -v tests.integration.agents.sessions.test_http_session_activity tests.integration.agents.sessions.test_http_activity_snapshot
.venv/bin/python -m unittest -v tests.integration.agents.sessions.test_http_session_activity.HttpDurableAgentSessionTests.test_corpus_revision_http_task_cancellation_propagates tests.integration.governance.agent_run_policy.test_http.AgentRunPolicyHttpTests.test_cancelled_write_acknowledgement_stays_unknown tests.integration.governance.computer_delegation_policy.test_http.ComputerDelegationPolicyHttpTests.test_cancelled_write_acknowledgement_stays_unknown
.venv/bin/python -m unittest -q tests.unit.app.server.test_web_shell_core_child
.venv/bin/python -m unittest -q tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_http_surface_does_not_import_concrete_layers tests.integration.extensions.lifecycle.test_plugin_command_admission
.venv/bin/python -m unittest -q tests.integration.extensions.lifecycle.test_http_plugin_lifecycle.HttpPluginLifecycleRouteTests.test_cancelled_route_settles_durable_success_before_requesting_rollover tests.integration.extensions.lifecycle.test_http_plugin_lifecycle.HttpPluginLifecycleRouteTests.test_cancelled_route_does_not_request_rollover_when_worker_rejects
```

The 29-case activity/snapshot run passed 28 in 231.005s and exposed the existing
read-cancellation bug. The subsequent three-case targeted run passed in 26.814s
after correcting that middleware, preserving the original assertion. Child
adapter: six passed in 1.262s. HTTP boundary and lifecycle admission: eleven
passed in 81.636s. Lifecycle cancellation: two passed in 13.192s.

Final disposable process rehearsal on the complete patch:

```sh
.venv/bin/python -m unittest -v tests.system.agents.sessions.test_session_stream_server_shutdown tests.system.agents.sessions.test_corpus_revision_server_shutdown tests.unit.app.development.test_development_supervisor_process.DevelopmentSupervisorProcessTests.test_actual_connection_plugin_rollover_drains_pending_browser_reads
```

**Three passed in 28.700s.** Uses ephemeral loopback ports, temporary homes and a
verbatim disposable copy of the actual Core Connections plugin, without OAuth
or model calls. The existing repository-only Conversations lifecycle test was
preserved and passed separately in 25.150s. Its declarative activation is
distinct from executable runtime loading. An outdated system-test response
expectation was corrected to include the already-existing `feedback_only`
field. Initial sandbox bind denials and fixture expectation failures were
preserved; these were not reported as product failures.

Safe command outputs are in `/private/tmp/branespace-runtime-drain-*-20260927*.log`.
Additional before/after details are in
`/private/tmp/session-stream-rollover-verification-20260927.md` and
`/private/tmp/branespace-plugin-rollover-drain-20260927/VERIFICATION.md`.
Ruff check/format and diff checks pass on all six changed Python files.
Affected structure checks pass; route module 980 lines, activity test 974.
All owned subprocesses, sockets and temporary homes were cleaned up. The user's
home, running servers, live plugins and permissions were untouched.

Limits: the original unlabelled request cannot be identified retrospectively.
This demonstrates one concrete matching failure mechanism, not attribution of
every shutdown trace. Already-running owner reads or effectful requests may
still exceed the short transport drain and follow their existing cancellation
and settlement rules; no arbitrary thread interruption or effect replay was
introduced. Active approval long polls were audited but not redesigned. No
full product suite, browser rehearsal or release qualification was run. A Core
restart when idle is needed to load these Core source changes into the user's
current process; no further environment reset is needed.

### 2026-09-27 — finite Registry reads during managed plugin rollover

**Mode: R&D.** The user reproduced the one-task graceful-shutdown timeout after
restarting with the observer fix, while installing Core Remote Tool Catalog
Caller. The earlier stream fix covered a real defect but did not establish the
identity of that user's outstanding request. The supplied trace still contains
only shared middleware provenance. Launch secrets were not copied into evidence.

A disposable reproduction establishes a second concrete cause: Core's managed
rollover used the one-second transport-drain budget intended for externally
requested shutdown. A normal Registry catalog read can make two sequential
five-second bounded transport calls. In the reproduction, a real catalog GET
was held at a local Registry while the actual caller plugin was installed and
enabled through normal HTTP lifecycle operations. The enable response was
delivered once; the Registry was released 2.5 seconds later. The unchanged
one-second budget forced cancellation and an HTTP 500 before the healthy read
could finish. A separate un-delayed GET first proved the Registry response valid.
The valid baseline failed in 20.440s. A first exploratory fixture had an invalid
empty-page count; that was corrected before this baseline and the final test.

The correction stays within Accepted ADR-164's existing host drain and lifecycle
ownership. Planned managed rollover now permits up to 30 seconds for admitted
requests to complete. This is a ceiling, not a fixed pause or a promise that all
dependencies finish. New channel intake, sequential execution-lane admission and
computer acquisition are fenced before that wait. Destructive custody shutdown,
presenter closure, worker settlement and runtime teardown remain in the existing
lifespan afterward. External shutdown initiated before managed draining retains
the one-second budget. An external signal arriving after the managed wait begins
can retain its remaining budget, but disqualifies a planned replacement.

The Shell's managed reconnection also needs a longer bounded observation window:
its previous fast-failure retries could stop after about nine seconds. Its
75-second managed window preserves exact generation and inventory verification,
locked commands, explicit recovery after exhaustion and no lifecycle replay.
The deadline is not reset by old-generation replies. An explicit recovery retry
cannot share and invalidate a session still being returned to an older attempt.
Sibling tabs use the same bounded managed wait without acquiring or clearing
the initiating tab's hold. Expired replies are rejected by elapsed time even if
a browser timer callback has been delayed. Ordinary transient recovery remains
unchanged.

A pure ASGI observer now reports `http_request_cancelled_during_shutdown` when
actual task cancellation occurs during drain. It includes only a verified host
endpoint identity, an allowlisted method and ASGI response progress. Raw paths,
query strings, credentials, request values and exception text are excluded.
Untrusted/custom endpoint metadata becomes `unknown`. Final ASGI send acceptance
is not claimed as delivery or durable-effect proof. Cancellation and genuine
timeout errors are preserved.

| Scenario | Expected behavior | Evidence / regression |
| --- | --- | --- |
| Actual caller enable overlaps finite Registry GET | Finish the read once, then replace Core | Valid baseline forced HTTP 500; corrected test returns 200 with `no-store`, same binding and new generation |
| Managed drain begins with host admission lanes | Fence new intake while retained requests complete | Idempotence, partial-fence failure/retry, preserved custody and ordinary stop ordering covered |
| A request genuinely never finishes | Keep a bounded deadline and report its endpoint safely | Actual Uvicorn with a scaled 0.2-second ceiling preserves timeout and cancellation diagnostics; process exits within five seconds |
| External stop before or during managed drain | Never classify it as permission to replace Core | Adapter tests cover both interleavings and the distinct drain budgets |
| Open stream or revision poll during replacement | Wake on drain and settle cleanly | Both real-process observer tests pass with the combined patch |
| Caller lifecycle with full source roots and aborted reads | No leaked observers; exact runtime readback | Separate baseline probe used actual MCP Gateway and caller: 18 aborted corpus polls and 15 concurrent inventory reads; passed in 26.850s |

Focused verification commands:

```sh
.venv/bin/python -m unittest -v tests.system.extensions.runtime_core.test_registry_catalog_rollover
.venv/bin/python -m unittest -v tests.unit.app.server.test_web_shell_core_child tests.unit.app.runtime.test_web_shell_supervisor.WebShellSupervisorTests.test_supervised_core_returns_private_rollover_exit_code_after_request tests.unit.app.runtime.test_web_shell_supervisor.WebShellSupervisorTests.test_supervised_core_does_not_classify_armed_external_shutdown_as_rollover
.venv/bin/python -m unittest tests.unit.app.channels.test_host_lifecycle tests.system.computer.executions.test_server_lifespan_shutdown.ServerLifespanFailClosedShutdownTests -v
.venv/bin/python -m unittest tests.unit.app.server.test_http_shutdown_diagnostics.HttpShutdownDeadlineTests -q
.venv/bin/python -m unittest -v tests.unit.app.server.test_web_shell_core_child.WebShellCoreChildServerTests.test_reserved_rollover_result_requires_internal_clean_shutdown tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_http_surface_does_not_import_concrete_layers
```

Results: actual Registry lifecycle one passed in 22.511s; adapters nine passed in
1.253s; lifespan fourteen passed in 0.044s; deliberately stalled real request one
passed in 1.818s. Diagnostic unit/ASGI checks: eight passed in 0.219s; the related
lifecycle response-finalizer/cancelled-mutation checks also pass. The final
external-stop classification and HTTP import-boundary check passed (two tests).

Combined disposable process rehearsal after the backend slices passed:

```sh
.venv/bin/python -m unittest -v tests.system.extensions.runtime_core.test_registry_catalog_rollover tests.system.agents.sessions.test_session_stream_server_shutdown tests.system.agents.sessions.test_corpus_revision_server_shutdown tests.unit.app.development.test_development_supervisor_process.DevelopmentSupervisorProcessTests.test_actual_connection_plugin_rollover_drains_pending_browser_reads
```

**Four passed in 50.640s.** Actual Core Connections activation/loading, actual
caller installation/enablement, controlled local Registry traffic, ephemeral
listeners, browser-binding renewal, and clean full restart are exercised. No
model calls, live home changes or live service restarts were performed. Owned
processes and temporary homes were cleaned up. Safe before/after evidence:
`/private/tmp/registry-rollover-delayed-read-20260927/VERIFICATION.md`,
`/private/tmp/branespace-managed-drain-integrated-20260927.log`,
`/private/tmp/branespace-managed-drain-adapter-20260927.log`, and
`/private/tmp/branespace-aborted-rollover-20260927/VERIFICATION.md`.

The full-source-root caller/MCP Gateway rehearsal was rerun on the completed
backend patch: **one passed in 25.886s**, including install/enable/activate/disable,
18 aborted revision reads, 15 concurrent inventory reads and full restart.
Command and final output:

```sh
PYTHONPATH=/Users/ivansivak/dev/projects/branespace .venv/bin/python -u /private/tmp/branespace-aborted-rollover-20260927/full-roots-probe.py
```

Output is `/private/tmp/branespace-aborted-rollover-20260927/full-roots-final.log`.
The source-root probe uses normal local lifecycle commands for the actual MCP
Gateway prerequisite; it configures or invokes no external MCP connection.

Final Shell verification from `shell/web`:

```sh
npm run test:interaction -- src/bridge/authority/managedRuntimeRecoveryDeadline.test.ts src/bridge/authority/managedRuntimeReconciliation.test.ts src/bridge/authority/stableShellAuthority.test.ts
npm run typecheck
```

**39 tests passed in 805ms; typecheck passed.** Includes delayed recovery beyond
30 seconds, fixed-window expiry, unchanged-generation exhaustion, late reply
rejection, explicit retry overlap, sibling recovery/expiry and unchanged ordinary
recovery. Independent Core and Shell challenge reviews closed with no unresolved
material findings. Focused Ruff/format, HTTP import-boundary and changed-source
size/directory checks pass. These are focused conformance results, not release
qualification or a real-browser interaction test.

Remaining limits: the user's historical request identity remains unprovable from
the original generic trace; the new diagnostic resolves that evidence gap for a
future occurrence. Unbounded or stalled dependencies can still exhaust the
managed ceiling and retain their existing uncertain-outcome rules. No full
product suite, release build, compatibility repinning or release qualification
was run. A test-tier inventory check encountered pre-existing drift (73 other
unregistered modules before these three new regression modules); its repository
counts/digests were not regenerated as part of this R&D slice.

### 2026-09-27 — MCP catalog review hides an unactivated caller

R&D scope: the last Tools step of a new Cloudflare MCP connection returned
generic HTTP 503 and “Catalog access cannot be reviewed for this connection
right now.” Read-only inspection found Core Remote Tool Catalog Caller v0.1.0
installed and enabled, with no activation event. MCP Gateway v0.1.4, MCP
Connections v0.1.0 and Core Connection Authorization v0.1.2 were activated.
The connection's authorization snapshot was ready, with no unresolved lease.
No credential contents were read. This establishes a concrete missing local
prerequisite; it does not certify Cloudflare's subsequent remote response.

Explicit gateway selection does not activate the separate catalog caller.
The existing exact caller check correctly refused authority, but erased this
recoverable cause into generic unavailability. A disposable reproduction with
the caller unactivated confirmed that failure after a successful gateway choice.
The correction classifies only consistent caller absence in an otherwise
healthy, sealed runtime, after validating the exact caller manifest contract.
Malformed/inconsistent runtime evidence, unrelated currentness failures and
unknown failures remain generic. No extra lifecycle inference, settings rebind,
permission grant or automatic activation was added.

HTTP now returns the bounded `409 remote_catalog_caller_unavailable` reason.
The Shell allowlists this exact response and shows named plugin activation
guidance in its standard alert, with **Open plugins** using existing navigation.
The saved connection details close only on that explicit action. Profile
permission review carries the same reason. Late responses remain scoped to
the original connection/read generation; OAuth reauthorization and gateway
reconfirmation retain their separate recovery paths. This is diagnostic and
presentation work under the existing ADR-159/160 ownership, not a new authority
or lifecycle rule.

| Sequence | Expected and observed result | Evidence / remaining limit |
| --- | --- | --- |
| Gateway selected; caller absent or enabled but unactivated | Actionable caller-unavailable response; no review-time event or network work | Focused HTTP regression; live read-only state confirms the unactivated case |
| Explicit activation → new Core generation → same saved gateway | Review succeeds with missing grant; only explicit authorization creates authority | Complete disposable ASGI application rehearsal using actual sibling-repository plugins and normal HTTP lifecycle commands |
| Ready OAuth → caller disable/remount → enable/activate/remount | Caller absence is reported; original ready OAuth snapshot, gateway choice and active exact grant survive recovery | OAuth integration regression, with DNS and vault reads forbidden during review/recovery |
| Canonical disable against an old mounted generation | Existing generic currentness refusal; fresh generation can classify caller absence | Focused HTTP regression; no stale-generation authority admitted |
| Unreadable or inconsistent runtime evidence | Generic sanitized failure, never a guessed plugin or sign-in repair | Focused owner/HTTP checks |
| Typed failure → Open plugins → fresh successful review | Explicit navigation; error clears on confirmed review without granting or discovering tools | Shell interactions and bridge tests |
| Old connection's delayed failure after refresh | No repair guidance appears in the new view | Shell generation-fence regression |

The actual-plugin rehearsal used Core Explicit Tools v0.1.2 as its supported
inert contract source, MCP Gateway v0.1.4 and MCP Connections v0.1.0 from the
sibling plugin repository, and Catalog Caller v0.1.0. It exercised connection
creation, saved gateway choice, failed review, exact HTTP activation, application
lifespan replacement, browser-binding renewal, successful review and explicit
catalog authorization. All six steps passed; zero DNS calls; the disposable
home and copied sources were cleaned. Exact command:

```sh
.venv/bin/python /private/tmp/catalog-caller-activation-20260927/rehearse.py --evidence /private/tmp/catalog-caller-activation-20260927/green.json > /private/tmp/catalog-caller-activation-20260927/green.log 2>&1
```

Exit 0. The preliminary rehearsal fixture incorrectly attempted to activate the
inert contract namespace; its setup failure is preserved and is not represented
as a product regression. Full scope, versions, observations and cleanup are in
`/private/tmp/catalog-caller-activation-20260927/VERIFICATION.md`. Content-free
live observations are in
`/private/tmp/branespace-catalog-caller-20260927/live-readonly.txt`.

Shell verification, from `shell/web`:

```sh
npm run test:interaction -- src/bridge/connections/remoteToolClient.test.ts src/host/system/connections/RemoteToolSetup.interaction.test.tsx src/host/system/connections/SystemConnectionsPanel.interaction.test.tsx src/bridge/functionTools/profiles/functionToolCatalogReadiness.test.ts src/host/permissions/FunctionToolGrantPanel.interaction.test.tsx
npm run typecheck
```

**124 tests passed across five files in 4.60s; typecheck passed.** Safe red/green
logs are `/private/tmp/catalog-caller-shell-red-20260927.log` and
`/private/tmp/catalog-caller-shell-green-20260927.log`.

Focused backend verification from the repository root:

```sh
.venv/bin/python -m unittest tests.integration.extensions.mcp_gateway.commands.test_http_catalog_prerequisites -v
.venv/bin/python -m unittest tests.integration.extensions.authorization.catalog.test_oauth_mcp.OAuthMcpCatalogTests.test_catalog_caller_reactivation_preserves_ready_oauth_and_saved_gateway -q
.venv/bin/python -m unittest tests.integration.extensions.mcp_gateway.catalog.test_catalog_authority.RemoteCatalogAuthorityTests.test_loose_caller_source_edit_preserves_exact_published_authority tests.integration.extensions.mcp_gateway.catalog.test_catalog_authority.RemoteCatalogAuthorityTests.test_invalid_caller_facts_fail_but_loose_source_removal_preserves_publication -v
.venv/bin/python -m unittest -v tests.architecture.http.test_surface_hygiene.ArchitectureBoundaryTests.test_http_contracts_are_framework_and_adapter_neutral tests.architecture.http.test_surface_hygiene.ArchitectureBoundaryTests.test_http_routes_do_not_import_command_policy_internals
```

Respectively: **4 passed in 53.422s**, **1 passed in 15.838s**, **2 passed in
13.360s**, and **2 passed in 0.076s**. The final four-case HTTP log is
`/private/tmp/branespace-catalog-caller-20260927/http-final.log`.
An initial successful eight-test run accidentally collected imported tests;
the module import was corrected, collection checked, and the exact four-case
module rerun on the final tree as recorded above.

Two old caller tests incorrectly expected loose source edits/deletion to
invalidate an already published immutable release. The source-edit expectation
was reproduced failing before correcting these tests to current ADR-159
publication continuity. Malformed manifest, inconsistent activation metadata,
canonical disable and stale mounted-generation refusals remain covered. No
production currentness check was loosened to accommodate the test correction.

Scoped Ruff check/format, diff whitespace and affected directory/source limits
passed. Independent Core and Shell review found no unresolved material finding.

No live home, connection, permissions or running service was changed by this
investigation. No Cloudflare request or paid model call was made. The integrated
rehearsal uses TestClient against the full ASGI application; it is not a browser
rendering test or an actual Uvicorn process rollover. Those transport properties
have separate preceding coverage. No exhaustive suite, release artifact build,
compatibility repin or release qualification was run for this slice.

## 2026-09-27 — Visible plugin activation badges

R&D presentation slice following the missing catalog-caller activation report.
Plugin cards previously relegated activation status to descriptive lifecycle
text, making installed/enabled but unactivated plugins easy to overlook.
Cards and details now share standard UIKit badges: amber **Not activated**,
green **Activated**, and neutral **Status unknown** / **Activation unknown**
when the relevant owner evidence is unavailable. Source-only contract definitions
and uninstalled entries are not flagged as requiring activation. Activation
labels are searchable and included in the card's accessible description.
An activation badge expresses only activation; existing runtime/currentness
information remains separate. Rendering does not invoke lifecycle actions.

| Scenario | Expected / actual result | Coverage |
| --- | --- | --- |
| Installed, enabled or disabled, without activation | Visible Not activated badge, regardless of activation-check eligibility | Parameterized component interactions; real browser synthetic inventory |
| Activated without a loaded runtime | Activated badge; separate runtime status remains truthful | Component interactions |
| Installation or activation evidence unavailable | Neutral unknown status rather than a guessed activation state | Component interactions |
| Inert source definitions or uninstalled entry | No false activation warning | Component interactions |
| Inventory refresh while details are open | Both card and dialog update; no automatic lifecycle command | Component interaction |
| Search for not activated | Only matching plugins remain visible | Disposable browser, two of three fixture cards |

Verification from `shell/web`:

```sh
npm run test:interaction -- src/host/system/plugins/SystemPluginsPanel.interaction.test.tsx src/host/system/plugins/RegistryManager.interaction.test.tsx
npm run typecheck
```

**41 tests passed in two files (2.52s); typecheck passed.** Existing JSDOM
`Window.scrollTo` warnings did not fail the suite. Logs:
`/private/tmp/plugin-activation-badges-tests.log` and
`/private/tmp/plugin-activation-badges-typecheck.log`.

From the repository root:

```sh
.venv/bin/python /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root shell/web/src/host/system/plugins
git diff --check
node /private/tmp/plugin-activation-badges-browser-20260927/server.mjs
```

Structure and whitespace checks passed. The temporary Vite fixture served the
actual SystemPluginsPanel and UIKit styles on isolated localhost port 5198,
with synthetic inventory and no Core connection. Browser inspection confirmed
badge appearance and search behavior. Screenshot:
`/private/tmp/plugin-activation-badges-browser-20260927/activation-badges.png`.
The first fixture setup selected Solid's server export; fixing fixture module
resolution restored rendering without product changes. The fixture process
and browser tab were stopped after verification. No live home, activation,
permissions or running application service was changed. No backend or exhaustive
suite, release build, or release qualification was run for this UI-only slice.

## 2026-09-27 — CRM source growth, receipt contention and stale query admission

R&D investigation of the two reported maintenance traces and the concurrent
“Related items from Simple CRM could not be checked” warning. These are separate
failure paths sharing a generic indexing/relevance presentation. The first
maintenance trace reaches the exact domain-record cardinality check; a committed
CRM write can overtake the captured source revision. This is not a database lock.
The second trace was reproduced with actual SQLite writer contention at receipt
checkpoint settlement. The original diagnostic did not retain the native error
code, so the reproduction establishes a matching failure, not forensic proof of
the original SQLite code.

Content-free, read-only live inspection found failed, nonce-unconsumed CRM, ERP
and conversation query receipts with `relevance.invocation.source_no_longer_current`,
followed by later successful queries. The public reason alone is insufficient:
the same reason can occur after provider dispatch. No live home, permission,
release, connection or service was changed.

Fixes preserve ownership:

- The data layer distinguishes positively proved corpus growth from missing,
  regressed or malformed projections. The maintenance owner defers replanning
  only while its exact durable coordination record is unchanged and has no
  in-flight operation. Growth after settled work preserves its checkpoint.
- Eight standalone coordination mutations now acquire short queued transactions;
  existing outer transactions retain rollback ownership. Busy checkpoint
  admission retains the exact in-flight operation for receipt lookup. It never
  redispatches the provider call. Unknown commit/rollback outcomes remain unknown.
- The query owner permits one fresh admission only after every participating
  lane has exact durable proof that it never dispatched. It reconstructs focus,
  current routes, grants and nonces within the original deadline. Sustained
  proved pre-dispatch drift becomes HTTP 425 `relevance.source_refresh_pending`;
  the Shell uses its existing bounded backoff. Mixed, dispatched, unsettled and
  uncertain attempts do not qualify. No warning suppression was added.
- Diagnostic extraction recognizes fixed native SQLite codes even when caught
  before database-session exit. It accepts neither arbitrary class names nor
  exception prose, and supplies no retry authority.

| Scenario | Expected / actual focused result | Evidence / regression |
| --- | --- | --- |
| Canonical CRM write between source coordinate and count | Safe deferred plan, unchanged checkpoint, no provider dispatch or failure incident | Domain-record, production and maintenance contention tests; real-plugin rehearsal |
| Missing or regressed projection | Remains an error, never mislabeled as ordinary growth | Domain-record and production tests |
| Growth with an in-flight or changed coordination record | No benign pre-plan deferral; retain exact recovery | Maintenance contention tests |
| SQLite writer held after a completed provider receipt | Wait with exact in-flight identity, then receipt recovery without embedding replay | Native held-writer reproduction, coordination tests and real-plugin rehearsal |
| Enclosing transaction rollback | All coordination changes roll back together | Coordination SQLite regression |
| Lost COMMIT or ROLLBACK acknowledgement | Preserve uncertainty; do not convert to safe busy waiting | Coordination and contention regressions |
| Stale query snapshot rejected before nonce consumption | At most one fresh owner admission; current grant and original deadline rechecked | Real membrane and SQLite receipt regressions |
| All refreshed query lanes again proved undispatched | Exact no-store 425; existing Shell backoff, no generic failure panel | Real ASGI and both Shell bridge tests |
| Same public reason after dispatch, mixed lanes, missing settlement or forged proof | No automatic fresh admission or 425 | Adversarial query tests |
| Native SQLite error caught inside session / forged lookalike | Fixed code reported / untrusted metadata omitted | Content-free diagnostic regressions |

Focused commands from the repository root:

```sh
.venv/bin/python -m unittest tests.unit.relevance.test_domain_record_changes tests.unit.app.services.relevance.test_production tests.integration.relevance.maintenance.test_database_contention
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_database_contention tests.integration.relevance.maintenance.test_coordination_sqlite -q
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_coordination_sqlite.SQLiteHostProjectionCoordinationTests.test_checkpoint_and_promotion_keep_enclosing_transaction_rollback tests.integration.relevance.maintenance.test_coordination_sqlite.SQLiteHostProjectionCoordinationTests.test_lost_checkpoint_commit_acknowledgement_is_not_safe_write_deferral
.venv/bin/python -m unittest tests.integration.relevance.federation.test_stale_query_admission.StaleQueryAdmissionTests tests.unit.app.services.relevance.test_invocations tests.unit.app.services.relevance.test_coordinator -v
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_preparation -v
```

Respectively: **37 passed in 41.538s**, **25 passed in 162.066s**, **2 passed in
26.977s**, **39 passed in 15.266s**, and **8 passed in 108.680s**. These are
overlapping focused suites, not an aggregate count of distinct regressions.
Logs: `/private/tmp/crm-source-race-regression.log`,
`/private/tmp/relevance-coordination-contention-tests.log`,
`/private/tmp/relevance-coordination-outcome-tests.log`,
`/private/tmp/stale-query-admission-final.log`, and
`/private/tmp/stale-query-preparation.log`.

A final review found that refreshed discovery could switch to an authority-local
route: its readiness call also needs the original query deadline ceiling. The
existing ceiling is now passed through preparation to readiness, in addition to
query dispatch. The final focused command was:

```sh
.venv/bin/python -m unittest tests.integration.relevance.federation.test_stale_query_admission.StaleQueryAdmissionTests tests.unit.app.services.relevance.test_coordinator.RelevanceCoordinatorTests.test_slow_readiness_cannot_expire_a_healthy_query_before_dispatch tests.unit.app.services.relevance.test_preparation.ProductionRelevanceQueryServiceTests.test_readiness_and_query_have_distinct_durable_success_settlement -v
.venv/bin/python -m unittest tests.architecture.application.test_app_service_package_layout -v
```

**15 passed in 28.547s; 1 package-layout check passed.** Final deadline log:
`/private/tmp/stale-query-deadline-final.log`. This closes the readiness branch
without extending the original deadline or adding another retry.

HTTP boundary checks also passed (**2 tests, 0.092s**):

```sh
.venv/bin/python -m unittest tests.architecture.http.test_surface_hygiene.ArchitectureBoundaryTests.test_http_contracts_are_framework_and_adapter_neutral tests.architecture.http.test_surface_hygiene.ArchitectureBoundaryTests.test_http_routes_do_not_import_command_policy_internals -q
```

```sh
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_raw_database_failure_diagnostic_before_session_exit_is_content_free tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_raw_database_lookalikes_are_not_trusted_for_diagnostics tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_database_diagnostic_prints_only_validated_backend_codes tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_session_failure_metadata_accepts_only_native_closed_sqlite_codes tests.system.substrate.persistence.test_database.DatabaseInitializationTests.test_non_sqlite_lookalikes_and_uncertain_transactions_are_not_classified -v
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces tests.architecture.repository.test_accepted_operational_failure_adr -q
```

**5 diagnostic tests passed in 13.275s; 5 architecture tests passed in 5.649s.**
The raw-code regression was reproduced failing first. Safe evidence:
`/private/tmp/relevance-raw-diagnostic-red-20260927.log`,
`/private/tmp/relevance-raw-diagnostic-green-20260927.log`,
`/private/tmp/branespace-indexing-races-20260927/architecture.log`,
`/private/tmp/relevance-settlement-lock-repro.log`, and
`/private/tmp/branespace-indexing-races-20260927/live-content-free-evidence.json`.

From `shell/web`:

```sh
npm run test:interaction -- src/bridge/relevance/relevanceSemanticRecordClient.test.ts src/bridge/relevance/spatialSemanticNeighborhoodClient.test.ts src/modules/agentic/semantic/neighborhood.test.ts src/modules/spatial/records/neighborhood.test.ts
npm run typecheck
```

**136 tests passed across four files in 1.63s; typecheck passed.** Logs:
`/private/tmp/stale-query-shell.log` and `/private/tmp/stale-query-typecheck.log`.

The final complete disposable integrated rehearsal passed in **75.684s**, exit 0:

```sh
.venv/bin/python /private/tmp/branespace-index-races-final-20260927/rehearse.py > /private/tmp/branespace-index-races-final-20260927/run.log 2>&1
```

It wraps the repository's normal lifecycle rehearsal with deterministic race
injection. Actual plugins: Core Conversations 0.2.5, Local Vector 0.1.3 and Simple
CRM 0.6.0; model embedding is an offline deterministic fixture. It exercises
normal install/enable/activation/settings/permissions, historical indexing,
canonical conversation growth, target coalescing, output during embedding and
finalization, receipt recovery, composition restart, partial rebuild/revocation,
explicit regrant, release/model/dimension change, overlapping queries, plugin
disable and recovery. The final source hashes remained unchanged during the run.

The CRM count race preserved the checkpoint and made no provider call or failure
incident. The blocked receipt write made one embedding call, then recovered that
same exact operation by receipt lookup with the count still one. The stale CRM
query made two admissions and zero embeddings: first a durable failed receipt
with unconsumed nonce, then explicit indexing-pending preparation. After ordinary
maintenance, a later explicit query succeeded with one embedding; the original
receipt was unchanged and operational mode was Normal. Total fixture embedding
calls for the complete workflow: 17; remaining newly started threads: 0.

Interface limits: full ASGI TestClient, normal CRM HTTP creation and status
inspection, and actual mounted plugin execution were used. The CRM-only stale
query invokes the production query owner with its already-authorized HTTP caller
and internal source filter because federation HTTP has no source filter. This is
not a new browser-rendering, live-provider, or Uvicorn process-restart test.
Shell polling/projection behavior is covered by the focused interaction tests.

Safe evidence is in `/private/tmp/branespace-index-races-final-20260927/result.json`
and `run.log`. Two preliminary fixture errors were preserved: expecting 200 from
normal CRM creation (which returns 201), and expecting pending while the manual
fixture's background owner was stopped with no scheduled job. The latter was
verified without embedding by `inspect-pending.py`, then corrected by normal
manual reconciliation after the injected write. The corrected isolated query
slice passed in 10.837s before the final full fresh-home run. These fixture errors
did not justify any production relaxation. Red scripts/logs/results, targeted
results and final source hashes are retained in the same evidence directory.
`VERIFICATION.md` records the final command, interface limits and cleanup. All
owned clients and worker threads were stopped; no standalone service was started.
Synthetic fixture homes remain inert beside the evidence for reproducibility.

Scoped Ruff, source/directory limits, HTTP and package boundaries, and final
whitespace checks passed. Independent review found no material issue in the
three fixes or the diagnostic change. Earlier unrelated dirty-tree work was
preserved.

Separate observed limit: after an earlier embedding operation completes, source
growth during a subsequent worker preflight can prevent that next operation
from entering the provider. At that reproduction point, ADR-161 permitted terminal
abort only when the entire unfinished generation never dispatched to the model.
The local-vector plugin conservatively returned unknown in this sequence.
Reproduction: `/private/tmp/crm-preentry-recovery-reproduction.py`; result:
`/private/tmp/crm-preentry-recovery-result.json`. A narrow rule amendment was
proposed for explicit review; the following entry records its subsequent approval
and implementation. The three fixes above did not weaken that recovery rule.
Long writer overload outside the narrowly proved admission cases, real provider
failures, revoked authority and genuinely uncertain effects remain reportable.

No exhaustive suite, release artifact build, compatibility repin, paid model
call or release qualification was run. This bounded investigation does not
establish an unbounded concurrency guarantee.

## 2026-09-27 — Approved recovery after confirmed earlier indexing work

Mode: R&D. The owner approved the narrower proof proposed in the preceding
entry. ADR-161, ADR-167, the Current Decision Spine, and the security policy now
permit closure of an exact current operation that never dispatched when every
earlier dispatch has an exact completed receipt, no unresolved operation or
effect remains, and a provider transaction records a terminal tombstone that
excludes late execution. Absence of a row alone is not proof. Earlier receipts,
history, and checkpoint remain unchanged. A successor needs fresh identities
and current grants; it may recompute confirmed work but cannot replay an
uncertain effect. No new kernel contract or concrete-plugin dependency was added.

Local Vector 0.1.4 replaces its whole-generation no-dispatch condition with
a bounded provider-private journal proof. It validates prior operation, batch,
generation, ranking, coverage and checkpoint evidence, then closes the current
operation and abandons the building generation atomically. Recovery neither
reads content/model bindings nor calls embeddings. Existing terminal unknown
outcomes are not reinterpreted. Additive migration 003 indexes the scoped proof
queries; migrations 001/002 remain byte-identical. The applied source version is
0.1.4, with both runtime artifact declarations updated.

| Scenario | Expected / actual focused result | Evidence / regression |
| --- | --- | --- |
| Earlier APPLY completed; next operation absent or reserved before dispatch | Exact abort, prior receipt retained, generation abandoned | Two reproduced red cases; provider dispatch-checkpoint tests |
| Reopen database and repeat exact recovery | Same terminal proof, no embedding or changed prior receipt | Provider restart/idempotency regression |
| Late dispatch races recovery | Recovery wins and late dispatch fails, or dispatch wins and outcome stays unknown | Both orderings in provider regression |
| Missing/corrupt receipt, mismatched identities, orphan batch, lost creation witness, invalid flags or another unfinished operation | No safe abort proof | Provider adversarial regressions; independent SQL-NULL probes |
| Current abort after an earlier Core checkpoint | Preserve checkpoint, completed receipt and closed-operation evidence across reopen | New SQLite coordination integration test |
| 128 prior completed operations | Proof fits host result budgets | Independent probe: 1,864 cells, 289,714 bytes, at most 128 rows per fetch |
| More than 128 prior operations | Conservative unresolved outcome; operator recovery required | 129-operation boundary regression |
| Large unrelated retained history | Indexed scoped lookup; no global journal scan | 20,000 operations plus 20,000 batches, 50,000 SQLite VM-instruction bound; independent query-plan inspection |
| Apply migration 003 to an existing plugin database | Add indexes without altering earlier receipt data | Migration preservation regression |

Focused provider command from the Core repository root:

```sh
PYTHONPATH=/private/tmp/vector-safe-recovery-20260927/plugin:/private/tmp/vector-safe-recovery-20260927/plugin/tests .venv/bin/python -m unittest test_dispatch_checkpoint test_operator_retirement test_projection_lifecycle test_contract_and_registration
```

**70 passed in 1.503s.** Independent recovery-class run: **11 passed in
0.443s**. Ruff and format checks passed for six changed Python files. Safe
evidence, reviewed patch, baseline/draft hashes and exact commands are in
`/private/tmp/vector-safe-recovery-20260927/{RESULTS.md,verification.log,provider-recovery.patch,changed-files.json}`.

Core regression commands:

```sh
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_coordination_sqlite.SQLiteHostProjectionCoordinationTests.test_nondispatch_abort_preserves_a_previously_completed_checkpoint tests.integration.relevance.maintenance.test_service.HostProjectionMaintenanceServiceTests.test_terminal_not_committed_recovery_invalidates_without_checkpoint_advance tests.integration.relevance.maintenance.test_service.HostProjectionMaintenanceServiceTests.test_unknown_embedding_effect_freezes_generation_without_automatic_retry -v
.venv/bin/python -m unittest tests.integration.relevance.maintenance.test_coordination_sqlite.SQLiteHostProjectionCoordinationTests.test_nondispatch_abort_preserves_a_previously_completed_checkpoint -v
.venv/bin/python -m unittest tests.architecture.repository.test_accepted_semantic_snapshot_adr.AcceptedRelevanceAdrTests tests.architecture.repository.test_accepted_operational_failure_adr -q
```

The first command passed both existing recovery tests but exposed an invalid new
fixture coverage value (`partial` instead of `lagging` for watermark 1/target 2).
Correcting that fixture made the new test pass in **13.993s**; no production
relaxation was needed. Logs: `/private/tmp/vector-safe-recovery-core-tests-20260927.log`
and `/private/tmp/vector-safe-recovery-checkpoint-20260927.log`. The final ADR
checks passed **9 tests in 0.018s**. Seven applicable ADR register metadata/link
checks also passed. Scoped Core Ruff, formatting, whitespace and the maintenance
test directory structure checks passed.

Independent review found and corrected one performance defect in the draft:
the bounded result query initially scanned unrelated historical rows. The final
queries use persistent indexed searches, with no global scan, automatic index
or temporary sort. No remaining material review finding was identified.

The complete disposable integrated rehearsal passed, **exit 0 in 73.600s**:

```sh
.venv/bin/python /private/tmp/branespace-preentry-after-receipt-20260927/rehearse.py --draft-provider /private/tmp/vector-safe-recovery-20260927/plugin > /private/tmp/branespace-preentry-after-receipt-20260927/run.log 2>&1
```

Actual mounted plugins were Local Vector 0.1.4, Simple CRM 0.6.0 and Core
Conversations 0.2.5, installed/enabled/activated through the normal disposable
workflow. A normal CRM HTTP write between a completed APPLY and the real next
worker invocation caused the real currentness fence to reject before provider
execution. Recovery entered only `recover_receipt`, returned exact
`not_committed`, preserved the earlier checkpoint/receipt/history, and made no
embedding call (1 before refusal, 1 after closure). A fresh authorized successor
promoted and Operational status changed from Alternate/1 issue to Normal/0.

The same case with maintenance authority revoked before recovery also closed
only the exact operation, with embedding count unchanged (3 to 3). No successor
or embedding occurred while revoked; an explicit HTTP regrant allowed ordinary
fresh work and promotion. Each refused operation had zero provider execute
entries and exactly one receipt-recovery entry. The complete baseline also
passed restart, upgrade, explicit unknown-outcome retirement, model/dimension
changes, query, partial-work and permission cases. There were 18 deterministic
fixture embedding calls overall; no paid or network model calls occurred.

Evidence: `/private/tmp/branespace-preentry-after-receipt-20260927/{VERIFICATION.md,result.json,run.log}`.
The first attempt's scheduler-order assumption failed after 19.024s because
another eligible conversation job ran before the target CRM recovery. Its
script/log/result were preserved as `attempt1-scheduling-*`; the corrected
fixture permits bounded unrelated successful scheduler steps and asserts the
exact target identity. No production change was made for that fixture failure.
All eight recorded Core source hashes stayed unchanged during the passing run;
all owned clients/workers closed and zero newly started threads remained.

Interface limits: actual plugins, SQLite, full ASGI TestClient, normal CRM HTTP
writes/grants/status and maintenance owner execution; deterministic offline
embedding and manual scheduler driving. This was not a browser-rendering,
standalone Uvicorn restart, live-model or release-qualification run. The provider
proof remains bounded to 128 prior operations and cannot reconcile lost or
rolled-back private storage. Existing terminal unknown outcomes are preserved.

The owner approved finishing after the explicit two-file structural exception
request on 2026-09-27. This narrow exception retains existing `store.py` at 2,009
lines (down from 2,032) and `test_projection_lifecycle.py` at 2,168 (down from
2,177); it does not waive other limits or authorize future growth. The new
recovery module is 217 lines, expanded dispatch tests are 602 lines, and the
runtime stays at 15 files.

The exact reviewed delta was applied to
`/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector` with
`/private/tmp/vector-safe-recovery-20260927/apply-reviewed.py --apply`. All 12
paths matched their preserved dirty baseline before writing, then matched the
reviewed after-hashes. Independent closeout confirmed those hashes, unchanged
migrations 001/002, version 0.1.4 in both metadata files, and valid runtime
artifact/migration declarations. Unrelated work was preserved.

Post-application focused command from the Core repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector:/Users/ivansivak/dev/projects/branespace_plugins/relevance.local_vector/tests .venv/bin/python -m unittest test_dispatch_checkpoint test_contract_and_registration -v > /private/tmp/vector-safe-recovery-20260927/applied-source-tests.log 2>&1
```

**31 tests passed in 0.872s** against the applied source. Scoped Ruff and final
whitespace checks passed. The previously verified full 70-test and integrated
rehearsal inputs match the applied plugin bytes; unchanged scenarios were not
rerun. `/private/tmp/vector-safe-recovery-20260927/APPLICATION.md` supersedes the
pending-application status in the earlier draft `RESULTS.md`.

Installed immutable releases, the live home, running services and Registry
state were not changed. Normal explicit Plugin updates/replacement/activation
is still required to use this source change in the user's environment; merely
restarting Core does not replace the installed plugin. No exhaustive suite,
release qualification, artifact build or compatibility repin ran.

## 2026-09-28 — Mixed-source pending coverage and dispatched-query diagnostics

Mode: **R&D**. Trigger: a 20–30 second “Related items from Simple CRM and
Simple ERP could not be checked” notice with “Review indexing”, clearing later.
The screenshot alone was not evidence of a maintenance failure.

Read-only live inspection confirmed active Local Vector **0.1.4**, matching all
18 activated runtime artifacts, and 168 recent query receipts: **165 succeeded,
three CRM outcomes unknown** (two deadlines, one provider failure). ERP was
41/41 successful and Conversations 86/86. Preparation-only busy responses have
no query receipt, so those totals cannot exclude transient pending coverage.
The supplied `provider_invocation_failure` for `66b96eb1-2c07-4657-ac70-aea29ca2903c`
confirmed `phase=provider_handler`; `code=unavailable` did not retain its cause.
It is not proof of SQLite contention or an indexing failure. Later successful
queries neither settle nor erase those older unknown outcomes.

Evidence: `/private/tmp/branespace-relevance-forensics-detailed-20260928.json`
and its read-only script; no live query/model API call or live write was made.

| Sequence | Expected and actual result | Regression/evidence |
| --- | --- | --- |
| Accepted source plus a host-local source changing before provider entry | Keep accepted results; classify only the exact proved nondispatched source as pending; no repeated accepted work | Real SQLite receipt/fence tests and real-plugin mixed HTTP200 rehearsal |
| Older timed-out worker occupies its invocation lane; new exact query never enters | New request is busy only with terminal FAILED/unconsumed nonce and exact identity proof; retain older unknown outcome | Real occupied deadline-lane fixture; both conversation and record HTTP adapters return429; mixed results stay200partial |
| Missing/mismatched receipt, consumed nonce, foreign operation nonce or unknown outcome | No pending normalization or safe-repeat inference | Focused negative receipt tests |
| Mixed pending source before particles or after previous results become empty | Existing Related disclosure remains reachable, with incomplete coverage and explicit refresh; no composer warning or forced particle layout | Actual Chrome/Cards regressions, CSS checks, isolated browser at1280 and820px |
| Pending coverage during an explicit refresh | Keep the disclosure open and disable unavailable refresh; no timer-triggered query | Fake-clock30-second presentation and callback assertions |
| Genuine generic provider failure | Finite existing warning grace, then failure notice and Try again when admitted; no false Review indexing | Source-notice regression and real browser |
| Known indexing attention or missing permission | Immediate owner-specific action remains available | Focused source-notice regressions |
| Exception before generic provider membrane sanitization | Log only validated operation ID, fixed stage/families, verified host sites and validated SQLite code; preserve original result/revocation | Query context tests and shared maintenance/settlement privacy tests |
| Forged Core traceback filename or copied host namespace | No private path, newline or canary in diagnostics | Red reproduction and adversarial regression; actual host frames remain visible |

Owner changes stay transport-neutral. The query owner validates durable proof
and supplies bounded presentation facts. HTTP adapts those facts. The Shell
projects pending coverage separately from failures and offers an explicit
refresh; it does not retry a mixed response automatically. Existing all-source
stale-before-entry readmission stays bounded to one fresh admission within the
original deadline. No new kernel primitive, plugin identity branch, database
schema, permission bypass or operational-failure dismissal was added.

The generic exception cause used to disappear before relevance-specific code
could diagnose it. New `relevance_query_provider_failure` and
`relevance_query_deadline` lines preserve content-free evidence at that boundary.
The shared helper was hardened after independent review reproduced forged host
filename leakage. These diagnostics are not outcome proof or replay authority.

Exact focused verification commands from the Core checkout:

```sh
.venv/bin/python -m unittest tests.integration.relevance.federation.test_stale_query_admission tests.unit.app.server.test_relevance_federation_composition
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_provider_context tests.unit.app.services.relevance.test_invocations -q
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_maintenance_diagnostics_follow_cause_without_leaking_plugin_type_or_paths tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_worker_diagnostic_preserves_uncertainty_and_excludes_private_errors tests.integration.substrate.operational_failures.test_relevance_settlement.IndexingSettlementTests.test_unexpected_acquisition_failure_has_content_free_diagnostic_and_no_dispatch tests.integration.substrate.operational_failures.test_query_settlement.QuerySettlementTests.test_failed_resolution_publication_rolls_back_receipt_and_withholds_normal -q
```

Results: **33 passed in21.109s**, **30 passed in0.268s**, and **4 passed in27.449s**.
Logs: `/private/tmp/mixed-federation-deferral-final.log`,
`/private/tmp/relevance-query-diagnostics-20260928.log`, and
`/private/tmp/relevance-query-diagnostics-shared-helper-20260928.log`.

From `shell/web`:

```sh
npm run test:interaction -- src/modules/spatial/presentation/sourceNotice.test.ts src/modules/spatial/records/domainRecordSpatial.integration.test.ts src/modules/spatial/filtering/recordThreshold.interaction.test.ts src/modules/spatial/styles/spatial.css.test.ts
npm run typecheck
```

**52 tests passed, four files,1.83s**; full Shell typecheck passed. The final
subsequent change only sets the existing typed element's `hidden` property and
adds CSS/its assertions. The record integration needed its existing browser
emulation for Kobalte's transient `calc(NaN%)`: an isolated unchanged-slider
reproduction proved the jsdom parser discrepancy before this fixture-only fix.
Logs: `/private/tmp/source-notice-browser-closeout-20260928.log`,
`/private/tmp/source-notice-current-empty-typecheck-20260928.log`, and
`/private/tmp/source-notice-slider-baseline-20260928.log`. Scoped Ruff,
formatting, diff checks and file/directory structural limits passed. Full app
package inventory detected unrelated concurrent `remote_channels/operational.py`
inventory work; the exact query package inventory passed separately. That
unrelated file was not changed by this slice.

The disposable integrated command passed, **exit0 in27.394s**:

```sh
.venv/bin/python /private/tmp/relevance-mixed-pending-20260928/rehearse.py > /private/tmp/relevance-mixed-pending-20260928/run.log 2>&1
```

Actual Local Vector0.1.4, Simple CRM0.6.0 and Core Conversations0.2.5 used normal
installation/enablement/activation, settings and grants in a fresh home. A normal
CRM HTTP write just before its query entry produced200partial, preserved two
accepted conversation results, retained the exact FAILED/unconsumed receipt,
and made one admission with one invocation attempt per source. No embedding
occurred in that mixed request; indexed conversation focus was reused. Ordinary
maintenance then a new explicit query succeeded with one embedding call and
unchanged old receipt. Deliberately losing a real CRM provider return remained
outcome_unknown and generic, with no repeat. Six deterministic embedding calls
occurred overall. No paid/network model was used.

Three earlier fixture-only failures are retained: tuple-to-JSON conversion and
incorrect assumptions about one embedding call per query. Final assertions
measure actual per-source calls and independently prove one admission and one
attempt per source. No production change was made for those fixture assertions.
All recorded source hashes stayed unchanged during the passing run; owned
clients/runtimes closed and no newly started threads remained. Evidence is in
`/private/tmp/relevance-mixed-pending-20260928/{VERIFICATION.md,result.json,run.log}`.

Limits: this slice fixes proved pending classification and misleading actions,
not the historical CRM handler exception. Its cause remains unknown until safe
cause evidence is available. It does not clear uncertain operation history or
prove every timing combination. No exhaustive suite, release qualification,
release artifact build, compatibility repin, live restart or live mutation ran.

Browser closeout used the actual current SpatialChrome, SpatialCards and UIKit
styles on isolated `127.0.0.1:5196`, with synthetic projection inputs and local
callback counters (no Core or network model connection). Pending coverage stayed
quiet with zero automatic refresh callbacks; explicit Refresh incremented only
once. At820px the same disclosure and action were visible. Generic failure
showed Try again after its grace, indexing-attention showed Review indexing
immediately, and recovery cleared the notice. Prior nonempty results followed by
zero pending results retained `readerReady=true` while the Related disclosure
remained visible. Full spatial-mode disclosure also retained its refresh action.
No browser console errors were recorded. Screenshots:
`/private/tmp/relevance-mixed-pending-20260928/browser/{pending-wide,pending-narrow,true-failure}.png`.
The temporary viewport was reset, the fixture tab closed, and only the owned
Vite process was terminated; port5196 has no listener. Final `git diff --check`
passed. Browser evidence is presentation-only; the separate actual-plugin ASGI
rehearsal supplies lifecycle and contract evidence.

## 2026-09-28 — Typed conversation consent and approval observation recovery (R&D)

Scope: the reported CRM **Always allow for this conversation** decision and the
brief **File approval needs attention** notice during an otherwise normal Run.
Current Accepted ADR-159 and its 2026-09-28 typed remembered-consent amendment
already admit this exact conversation scope. This slice repairs conformance;
it adds no grant, consent scope, plugin-specific policy, or replay authority.

Read-only inspection of the reported conversation found two CRM approval
records that remained prepared until their two-minute deadlines, then became
invalidated. Neither was approved or consumed, and neither dispatched a CRM
Move. The Web proof validator still rejected all remembered non-MCP decisions,
although the owner and Shell advertised typed conversation consent. A delayed
pending observation then converted every previously submitted decision into
`outcome_unknown`, even when its HTTP receipt had explicitly said `rejected`.
This explains both the failed click and the misleading second warning.

The separate file observer had two defects: an already admitted long poll could
lose its normal closed response when the Run retired its presenter; and one
failed background read immediately claimed that file approval needed attention,
even without a pending file request. These were reproduced with controlled
closure/retirement ordering and failed status reads, not inferred from screenshots.

| Scenario | Expected and actual after repair | Regression / evidence |
| --- | --- | --- |
| Typed CRM conversation choice through Web HTTP | Exact signed v2 proof accepted; schema read and subsequent contact creation both succeed; one scoped consent, one created contact, two successful receipts | `test_typed_web_consent`; actual sibling CRM/ERP installation and activation, saved Profile, grants, ASGI routes, host worker and durable receipts; deterministic model only |
| Typed Profile scope or obsolete authority leaf | Rejected before CAS; valid exact nonce remains usable; proof cannot be consumed twice | `test_remembered_web_proof` (both tests failed before correction) |
| Delayed old pending review after a decision | Old controls stay unavailable; known receipt is not recast as unknown; a genuinely unknown receipt remains unknown; no second decision POST | Five receipt-state cases in `functionToolRememberedConsent.test.ts` (four failed before correction) |
| Core acknowledges queued tool decision | Applying decision / waiting for confirmation; no false unknown warning and no second approval controls | `functionToolControls.test.ts`; Chrome click on actual production controls |
| Next tool review arrives before previous decision reply | New exact controls appear immediately; old late reply cannot hide or replace them | Focused UI regression failed before correction, now passes |
| Approved decision after observer failure | Keep a reachable read-only recovery action; acknowledge receipt without claiming the next status was read | Focused tool and file control tests |
| Normal file owner close during admitted wait | Content-free closed response survives child retirement; no new read admitted after closure | `test_terminal_wait`; old implementation failed the controlled race |
| Authority revoked before close | No closure receipt minted; waiter remains unavailable | `test_terminal_wait` |
| One failed background file-status read, then closed | Quiet read-only retry; no warning, approval attention, or decision submission | UI regression and Chrome rehearsal: two reads, zero warning displays, zero submissions |
| Persistent background file-status failure | Recovery panel after a bounded five-second confirmation period; six failed reads at one-second spacing, then observation stops | UI fake-clock test and Chrome; genuine review/decision uncertainty is not delayed |

Implementation remains within existing owners. Web proof validation recognizes
only the already-admitted typed `authentication_class=none`, exact execution
leaf, conversation-only lane. The artifact presenter retains an empty closure
receipt solely for already admitted waiters when closure was authorized. New
reads, revoked authority and private pending content cannot use that receipt.
The Shell retains decision outcomes, fences replies by exact review identity,
and retries only status reads. No effect or approval decision is repeated.

Verification commands (repository root unless stated otherwise):

```sh
.venv/bin/python -m unittest tests.integration.agents.function_tools.admission.test_typed_web_consent
# 1 passed, 48.467 s; real CRM Web HTTP workflow in a disposable home
.venv/bin/python -m unittest tests.integration.agents.function_tools.admission.test_remembered_web_proof tests.integration.agents.artifact_approvals.test_terminal_wait
# 6 passed, 40.943 s; proof rejection/admission and closure evidence
.venv/bin/python -m unittest tests.integration.agents.artifact_approvals.test_terminal_wait tests.integration.agents.artifact_approvals.test_approvals
# 23 passed, 31.049 s; includes expiry, revocation, lost commit acknowledgement,
# separate read/disclosure and no repeated consumption
.venv/bin/python -m unittest tests.integration.agents.function_tool_approval.review.test_remote_review.RemoteToolOperationReviewTests.test_remembered_scope_cannot_be_changed_after_signing tests.integration.agents.function_tool_approval.review.test_remote_review.RemoteToolOperationReviewTests.test_exact_rendering_and_real_web_decision_drive_three_completed_moves
# 2 passed, 30.451 s; disposable loopback MCP fixture, no external account
.venv/bin/python -m unittest tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.capabilities.test_typed_execution_context_adr
# 40 passed, 0.564 s
cd shell/web
npm run test:interaction -- src/modules/agentic/functionTools/functionToolControls.test.ts src/modules/agentic/functionTools/computerArtifactApproval.test.ts src/bridge/functionTools/execution/functionToolRunClient.test.ts src/bridge/functionTools/execution/computerArtifactApproval.test.ts src/bridge/functionTools/execution/functionToolRememberedConsent.test.ts
# 147 passed, 4.19 s
npm run typecheck
# passed
```

Ruff check and format check passed on the two changed Python modules and three
new tests. Affected source files remain below 1,000 physical lines (largest890)
and their directories have3–13 source entries with no mixed source layout;
generated `__pycache__` directories are excluded from that source inventory.
`git diff --check` passed. The original Shell baseline had135passes and one
outdated assertion: a transport failure now performs an additional public
`GET /api/v1/status`. Its assertion now checks the exact POST-plus-status-read
sequence and continues to prohibit resubmission or recovery after authority loss.
The loopback MCP tests initially could not bind sockets in the filesystem
sandbox; their authorized isolated rerun passed. Initial rehearsal setup mistakes
(missing fixture helper and an incorrect synthetic model envelope) were fixed in
the test harness; no production behavior was relaxed for them.

Browser evidence used actual production controls and deterministic transport
responses on isolated `127.0.0.1:15187`, separate from the actual-plugin ASGI
rehearsal above. It verified the explicit conversation choice, queued receipt,
receipt confirmation, quiet transient recovery and persistent failure recovery
controls. No browser console errors/warnings were recorded. Screenshot and
reproduction fixture: `/private/tmp/branespace-approval-rd-cA22kL/`; screenshot
`confirmed-pending.png`. The owned tab closed, server PID3391 stopped, and
port15187 has no listener. No live home mutation, server restart, plugin
activation, paid model call, environment reset or uncertain-effect replay ran.

Limits: historical failed turns remain historical and are not replayed. Core
must be restarted by its operator when idle to load the Python repair; the Shell
must load the updated bundle. These are focused R&D results, not release
qualification or an unbounded concurrency claim. The existing explicit test-tier
inventory has77 pre-existing missing module assignments, plus these3 new test
modules; it was inspected but not globally repinned in this slice. All new tests
were executed directly by the focused commands above. Exhaustive suites, release
artifacts, compatibility-lock regeneration and live CRM retesting were not run.

## 2026-09-28 — Read-only relevance queries during projection writes (R&D)

The five reported `relevance_query_provider_failure` traces all reached the
same data-layer predicate at the then-current `provider_database.py:687`:
reject an existing `-journal` file. Two failed after a read had finished and
three failed while opening its connection. `database_errors=unavailable` did
not identify a SQLite lock timeout; this was the host's own refusal. A normal
background maintenance write creates such a journal, so the predicate rejected
valid concurrent readers. This is a retrieval/custody race, not proof that the
index or embedding model failed.

Baseline HEAD: `07486693`, with substantial unrelated dirty work preserved.
Four deterministic real-SQLite interleavings reproduced the refusal. Restoring
only the old read-side journal predicate after the repair reproduced all four
errors again; safe traceback evidence is retained at
`/private/tmp/branespace-relevance-journal-rd-20260928/negative-control.log`.
The initial test callback used `count(*)`, which the existing SQL authorizer
rejects because SQLite reports no database name for its empty-column read.
The fixture was corrected to `count(document_id)` and the negative control
repeated; no SQL authorization rule was widened.

The data-layer read path now lets SQLite's read-only pager decide whether a
rollback journal is compatible with a read. URI `mode=ro`, `query_only`, SQL
authorization, exact file/release/migration bindings, deadlines, revocation and
result checks remain enforced. Maintenance admission still refuses an existing
journal, including its preliminary read-only sealing connection. No plugin
identity branches, kernel contracts, permission semantics, indexing algorithms
or UI warning rules changed. This follows SQLite's documented distinction
between an active writer's journal and a hot journal requiring recovery:
[locking protocol](https://www.sqlite.org/lockingv3.html) and
[read-only rollback refusal](https://www.sqlite.org/rescode.html#readonly_rollback).

| Scenario | Expected and actual result | Regression/evidence |
| --- | --- | --- |
| Seal and open a reader while a writer holds a journal | Read the committed snapshot; after commit a fresh read sees the new row | New `test_provider_database_read_concurrency` test |
| Start an already prepared read during a write | Successful read, no invented provider failure | New focused test; old predicate negative control fails |
| Writer starts after the read callback, before result release | Retain the valid read result | New focused test reproduces the post-read trace |
| 16 concurrent readers and one background writer | All 16 enter their read snapshots together and return committed data; writer then commits | Barrier-coordinated test, no timing-only stress assumption |
| Writer subprocess spills pages and exits without commit/rollback | Both new and prepared reads refuse recovery; database and journal bytes remain unchanged | Actual crash fixture; `SQLITE_READONLY_ROLLBACK` verified |
| Revoked read authority or attempted write through read facade | Refuse before release/effect | New adversarial test plus existing custody tests |
| Real CRM indexing transaction overlaps message query | Web API returns HTTP 200 with complete empty message result; maintenance succeeds; zero operational issues | Added scenario in the disposable real-plugin rehearsal |
| Restart, revoke/regrant, explicit rebuild, model/dimension change and plugin disable | Existing authority, generation and uncertain-effect recovery behavior remains intact | Complete disposable rehearsal passes |

Exact verification commands from the repository root:

```sh
.venv/bin/python -m unittest tests.integration.relevance.runtime.test_provider_database_read_concurrency tests.integration.relevance.runtime.test_provider_database tests.unit.app.services.relevance.test_provider_context tests.unit.app.services.relevance.test_invocations tests.architecture.repository.test_accepted_semantic_snapshot_adr.AcceptedRelevanceAdrTests
# 49 passed in 0.443 s. Deliberate failure/timeout fixtures emit safe diagnostics.
.venv/bin/python -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins --work-dir /private/tmp/branespace-relevance-journal-rd-20260928
# Exit 0. Real vector/CRM/conversation plugins through install/enable/activate,
# settings, grants, HTTP, maintenance and restart. Deterministic embedding
# fixture only: 16 calls, no paid model or external service.
.venv/bin/python -m ruff check branespace/data_layer/sqlite/relevance/projections/provider_database.py tests/integration/relevance/runtime/test_provider_database_read_concurrency.py tools/development/reliability_rehearsal.py
# Passed.
.venv/bin/python -m ruff format --check branespace/data_layer/sqlite/relevance/projections/provider_database.py tests/integration/relevance/runtime/test_provider_database_read_concurrency.py
# Passed, 2 files already formatted.
git diff --check -- branespace/data_layer/sqlite/relevance/projections/provider_database.py tests/integration/relevance/runtime/test_provider_database_read_concurrency.py tools/development/reliability_rehearsal.py docs/development/reliability-scenario-ledger.md
# Passed.
```

The engineering skill's read-only structure checker passed separately for
`branespace/data_layer/sqlite/relevance/projections`,
`tests/integration/relevance/runtime`, and `tools/development`, using its default
policy. No source file or directory limit was increased. The safe verification
summary and disposable rehearsal home remain in the directory above; all owned
test processes completed. No live home, running service, grant or active release
was changed. No reset, reindex or plugin release update is needed for this code
fix; the operator must restart Core when idle to load it.

Limits: this proves the reproduced read/write interleavings, not 16 full
model-driven Agents under sustained production load. Genuine exclusive-lock
timeouts, damaged databases and abandoned hot journals remain failures; query
does not repair them or replay effects. Browser presentation was unchanged and
no browser rehearsal or exhaustive/release gate ran in this slice. The existing
test-tier inventory still has unrelated missing module assignments plus this
new test module; it was inspected, not globally repinned. The new tests ran
directly in the focused command above.

## 2026-09-28 — Query availability versus historical uncertainty (R&D)

The reported seven active issues were inspected without changing the live home.
They were seven historical query incidents, not seven newly failed indexes:
five matched the read/journal refusal diagnosed in the preceding slice; one was
an unfinished query across a Core restart; and one was a completed response
whose claims could not be released. The six uncertain attempts belonged to
conversation `038f3003-d071-4d18-9b69-5382c13c3347`; the known response rejection
belonged to `e1a167e2-c263-4a77-bb8c-bd5e3eec4b2b`, which had not subsequently
been queried. In the current runtime, 27 later queries succeeded with durable
availability proof and no new failures. Reindexing supplied no proof about
these separate query outcomes. Original exception prose was not retained and
cannot be reconstructed from these records.

The owner explicitly approved **separating availability from historical
uncertainty**. ADR-156/167 and the Current Decision Spine now admit that bounded
distinction for host-local read-only queries without connection custody. The
query owner captures affected incidents before a separately authorized query,
then resolves availability only on a complete, current, validated result with
proved completion. Durable records must match the conversation, provider release,
route, caller, purpose and permission scope. Resolution uses the original
captured observation revision. It changes neither old query receipts nor their
uncertain observation outcomes and grants no replay or child-effect settlement.
Opaque/authority-local routes and missing legacy scope proof remain excluded.
The kernel and status UI still use their generic resolution contract; no concrete
plugin identity or indexing algorithm was added to either.

A second defect was reproduced independently: the durable invocation nonce was
consumed **before** opening the host-only read database context. Setup could fail
before any plugin entered, yet its receipt became uncertain. The nonce now moves
to the last guarded boundary immediately before the concrete handler call.
Setup failures settle as undispatched failures. Source, runtime, grant and
deadline checks remain in place, including changes during context preparation;
actual dispatched failures retain conservative uncertainty. The narrow context
wrapper moved into the existing relevance runtime package to keep the invocation
module within the source-size bound.

| Scenario | Expected and actual result | Evidence / coverage |
| --- | --- | --- |
| Read database setup fails before concrete handler entry | No nonce consumption, model call or uncertain incident; the next normal query succeeds | Unit negative control failed before repair; focused admission test and actual-plugin HTTP rehearsal pass |
| Deadline or grant changes during setup | Refuse before handler entry and preserve the correct reason | Focused `test_setup_cannot_admit_provider_after_deadline_or_grant_revocation` and existing grant regression pass |
| Six old unknowns plus one rejection in another conversation | First conversation's new accepted query resolves only its six availability incidents; the other conversation's later success resolves its own rejection | New real-SQLite availability regression; canonical projection rebuild preserves unchanged uncertain history |
| Different conversation, release, permission scope, opaque route or missing historical identity | Supplies no recovery proof | Focused negative cases pass |
| Partial/stale/unavailable result, unproved completion, or failed capture | Old incidents remain active; no query replay | Focused negative cases pass |
| A newer failure observation arrives while a query runs | Captured revision cannot clear the newer observation | CAS and foreign-capture regression pass |
| A fresh failure occurs after recovery | It becomes a new active incident; replaying the old resolution is idempotent | Recurrence regression passes |
| Receipt/resolution persistence fails | Atomic write rolls back; Normal status is withheld | Existing publication rollback regression passes |
| Real provider fails after dispatch, then Core composition restarts | Unknown remains active after restart; a new normal HTTP query restores availability, with old receipt and observation unchanged | Extended real-plugin disposable rehearsal passes |
| Nonempty related-conversation results | Complete accepted claims, not merely an empty-result happy path | Two canonical conversations queried through actual HTTP and LocalVector runtime |

Verification from repository root, preserving the dirty baseline at `07486693`:

```sh
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_invocations.RelevanceQueryInvocationTests.test_local_database_setup_failure_does_not_record_provider_dispatch
# Before repair: failed because the nonce was consumed once, with zero handler entries.
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_invocations
# Initial repaired invocation slice: 18 passed in 0.220 s.
.venv/bin/python -m unittest tests.unit.app.services.relevance.test_invocations tests.integration.relevance.federation.test_stale_query_admission.StaleQueryAdmissionTests.test_new_admission_rechecks_grants tests.integration.relevance.federation.test_stale_query_admission.StaleQueryAdmissionTests.test_setup_cannot_admit_provider_after_deadline_or_grant_revocation tests.integration.substrate.operational_failures.test_query_availability tests.architecture.repository.test_accepted_operational_failure_adr tests.architecture.repository.test_accepted_semantic_snapshot_adr.AcceptedRelevanceAdrTests
# 37 passed in 123.456 s.
.venv/bin/python -m unittest tests.integration.substrate.operational_failures.test_query_settlement.QuerySettlementTests.test_completed_rejection_recovers_on_current_same_conversation_query tests.integration.substrate.operational_failures.test_query_settlement.QuerySettlementTests.test_failed_resolution_publication_rolls_back_receipt_and_withholds_normal tests.integration.substrate.operational_failures.test_query_settlement.QuerySettlementTests.test_success_and_unknown_remain_separate_even_for_same_conversation tests.integration.substrate.operational_failures.test_query_availability
# Final capture-identity guards: 11 passed in 146.932 s.
.venv/bin/python -u -m tools.development.reliability_rehearsal --plugin-root /Users/ivansivak/dev/projects/branespace_plugins --work-dir /private/tmp/branespace-query-availability-rd-20260928
# Exit 0; normal installation/enablement/activation, grants, indexing, rebuild,
# upgrade/settings review, dimension change, restart, journal overlap, queries,
# plugin disable and unknown-query availability recovery all passed.
# 17 deterministic local embedding calls; no network model calls.
.venv/bin/python -m unittest tests.architecture.application.test_app_service_package_layout
# 1 passed in 0.026 s, after registering the new query runtime module and the
# already-present channel operational owner in the explicit layout inventory.
.venv/bin/python -m unittest tests.architecture.repository.test_accepted_operational_failure_adr tests.architecture.repository.test_accepted_semantic_snapshot_adr.AcceptedRelevanceAdrTests tests.architecture.application.test_app_service_package_layout
# Final architecture checks: 10 passed in 0.054 s.
```

Final Ruff check passed on all 13 changed Python files in this slice, and format
check passed on the 12 production/test files (the existing rehearsal keeps its
prior formatting). Scoped `git diff --check` passed. The engineering skill's
read-only structure checker, with its default policy, passed separately for
`app/services/operational_failures`, `app/services/relevance/query`,
`app/services/relevance/runtime`, `data_layer/sqlite/operational_failures`,
`app/server/features/operational_status` (all under `branespace/`),
`tests/integration/substrate/operational_failures`,
`tests/integration/relevance/federation`, `tests/unit/app/services/relevance`,
`tests/architecture/repository`, and `tools/development`. Each command used
`.venv/bin/python /Users/ivansivak/.agents/skills/elite-software-engineering/scripts/check_repository_structure.py --root <scope>`.
No structural exception or limit increase was introduced.

Intermediate failures were kept distinct from final results. An earlier
65-test batch had 64 passes and one failure: moving preparation before dispatch
initially lost the precise revoked-grant reason. The guard now retains that
reason, and the exact failed test passes in the 37-test command above. The first
eight-test availability run had one invalid stale-observation fixture: changing
only diagnostic text did not create a new observation identity. It now advances
the evidence revision and verifies actual compare-and-swap rejection. The layout
check initially identified the other slice's existing `remote_channels/operational.py`
as missing from its inventory; only that inventory was corrected, not the channel
implementation. No broad gate was repeatedly rerun.

The rehearsal log is `/private/tmp/branespace-query-availability-rd-20260928.log`;
its disposable home and plugin copies remain in the adjacent directory. Injected
failures deliberately emit safe diagnostics. There are no owned listening servers
or unfinished test processes. All operations used temporary homes and copied
plugin sources; the user's home, grants, active releases and running services
were not changed. No live reindex, restart, paid call or uncertain-effect replay ran.

Latency is a separate remaining limit, not hidden by this recovery change. The
27 live successful query-operation durations ranged from 0.962 to 9.728 s,
median 6.091 s; those receipts include orchestration and cannot identify model
or database time individually. Three warm HTTP queries in the disposable
two-conversation fixture took 0.8385, 0.8458 and 0.8358 s. These are descriptive
samples, not a production load guarantee. A separate content-free profile of
the disposable owner/provider paths found 15 provider database transactions and
946 SQLite execute calls in one provider query; most provider time was loading
the generation chain and repeatedly checking authority. In this runtime the
plugin document cache includes an operation-scoped database controller in its
key, so it reloads across query invocations. This identifies an optimization
target, not authority to reuse data across unproved scopes or skip live grants.
No cross-query permission cache or plugin algorithm change was introduced here.
The profile script/log and owner/provider reports are in `/private/tmp/branespace-query-availability-profile.py`,
`/private/tmp/branespace-query-availability-profile.log` and the rehearsal directory.
The first profiling attempt incorrectly activated two Python 3.14 profilers at
once and was refused before dispatch; separate successful passes corrected the
instrumentation without changing product code.

The substantive challenge pass checked cross-scope recovery, stale capture,
atomic publication, retained-receipt recovery, original outcome preservation,
and setup-versus-dispatch accounting. The exact-scope active capture is bounded
to 128 records; it does not scan all historical events. Legacy records lacking
proof and genuine uncertain effects remain inspectable and are never silently
settled. The operator must restart Core when idle to load this Python change;
normal new queries in the affected conversations can then publish recovery.
Past successful queries are not replayed or retroactively used as fresh proof.

This is focused R&D, not release qualification. No exhaustive suite, browser
presentation rehearsal, artifact rebuild, compatibility repin or live recovery
mutation ran. The existing test-tier inventory remains stale across unrelated
R&D additions; the new regression module ran explicitly in the commands above.
