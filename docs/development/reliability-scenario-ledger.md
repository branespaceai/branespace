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
