# Reliability investigation — 2026-09-23

R&D evidence, not architecture authority or release qualification. Core baseline:
`82fa4f6f214ec9c3d526bb01409b40025b1d0a2a`, initially clean. The
[historical handoff](permissions-upgrades-reliability-handoff.md) supplied seeds;
results below come from current inspection/execution. Three defects were fixed
with four new regression cases.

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
