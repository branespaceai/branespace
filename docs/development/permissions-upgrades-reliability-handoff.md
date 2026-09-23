# Permissions, plugin upgrades, and indexing: R&D handoff

Prepared on 2026-09-23 after the GUI and integration work was committed. The
implementation baseline observed while preparing this brief was `6e3cc442`
(`misc fixes`), with a clean working tree. Recheck the current commit, tree, and
installed runtime identities at the start of the next investigation.

This is a work brief and regression inventory, not an audit result, architecture
decision, or release evidence. Historical failures below may already be fixed.
The purpose is to verify their fixes across interacting states and find gaps.

## Objective and boundaries

Investigate and fix recurring integration failures across plugin discovery,
installation, activation, runtime loading, configuration, model/profile
selection, permissions, semantic indexing, and Shell recovery. Exercise real
transitions and durable state in disposable environments, not only isolated
happy-path functions. Finish with a bounded coverage matrix, fixes, focused
regressions, and explicit remaining uncertainty.

Work in R&D mode under [AGENTS.md](../../AGENTS.md). Read the
[Vision](../vision/VISION.md), [security policy](../../.github/SECURITY.md), and
[ADR register](../adr/README.md), then only the current Accepted anchors and
amendments governing the boundary being investigated. Do not load the entire
documentation corpus. Follow the
[Web Shell UX conventions](../../shell/web/src/brane_uikit/docs/web-shell-ux.md)
for any UI changes.

No blanket approval to restart the user's Core, alter their real home, change
their active plugin releases, grant permissions, or repeat model calls is
carried over from earlier one-off approvals. Use disposable homes and explicit
test identities. Inspect a real installation only as needed, without exposing
credentials, handoff tokens, private messages, or raw model data in evidence.

## Ownership and correctness to preserve

- Durable events are canonical. Settings, indexes, statistics, readiness, and
  UI state follow their governing owners and projection rules.
- Keep algorithms, provider behavior, and implementation preferences in plugins.
  The small kernel owns abstract contracts, policies, and state machines. HTTP
  adapts those contracts; the Shell presents them. SQL belongs in the data layer.
  Preserve the port boundary for future database backends; implementing a remote
  database is outside this task.
- Discovery, installation, enablement, activation, runtime availability,
  configuration, selection, authorization, index readiness, and retrieval
  readiness are different facts. Trace which owner supplies each fact.
- A selected provider or valid API key does not grant data access. An installed
  or upgraded plugin does not automatically inherit authority for a changed
  release, model, schema, source, or vector space. Apply only the equivalence or
  migration rules admitted by current Accepted decisions.
- Preserve exact release/settings bindings and user configuration. Do not make
  upgrades appear successful through broad rebinding, permissive fallbacks,
  direct database edits, or silent authorization renewal.
- Keep `outcome_unknown` and its evidence. A read refresh must not resubmit an
  effect, grant authority, retry an embedding call, or restart a job. Explicit
  recovery follows the existing operator contract.
- The UI must distinguish pending permission from unavailable setup, obsolete
  indexes, read failures, and recorded operational failures. It must recover
  after the underlying state changes without requiring a whole-page reload.
- Normal operational law is not a universal guarantee that all plugins and
  installation checks are healthy. Reconcile the scopes of projections rather
  than forcing every status indicator to the same value.
- Saved conversations and bookmarked local URLs must remain useful across Core
  and computer restarts. Do not introduce a lifetime conversation/session quota
  to solve retention of short-lived browser authority or presenter state.

Use the ADR register to resolve current decisions on plugin lifecycle and
settings, permissions, browser authority, capability policies, conversation
profiles, relevance federation, multimodal embedding, maintenance, and
operational failures. Read tool/MCP/OAuth decisions when their paths are in
scope. Supporting implementation plans cannot authorize a new ownership rule.

## Historical regression seeds

1. **Upgrade with stale configuration identity.** Local Vector Relevance 0.1.2
   encountered settings still bound to 0.1.1. The important mismatch involved
   persisted release/schema bindings, not merely a version string in source.
   Users saw `relevance.maintenance.route_unavailable`, unavailable semantic
   indexing, and no pending permission they could approve. Compare source,
   installed, activated, loaded, settings, and selected identities explicitly.
2. **Changed bytes under an activated version.** A required plugin changed
   beneath its activated release identity. Restarting or reauthorizing cannot
   legitimately repair this. Exercise the normal new-release lifecycle or exact
   restoration path, and check that the UI identifies the affected plugin.
3. **Uncertain indexing outcome.** An interrupted embedding/index attempt left
   an unfinished generation frozen. An explicit discard-and-rebuild recovery
   was added, preserving the original failure and warning of possibly repeated
   embedding work. Verify this remains explicit and restart-safe.
4. **Stale warning after authorization.** Permission was granted and the pending
   request disappeared, but the conversation warning remained. Other cases
   actually needed an index rebuild, not another grant. Test downstream refresh,
   currentness checks, and the difference between authorization and readiness.
5. **Contradictory or flickering projections.** Semantic warnings appeared and
   disappeared during normal reads; alternate law sometimes led to an empty
   operational window. Trace the source and scope of each status, stale async
   responses, and available recovery actions.
6. **Misclassified canceled reads.** A canceled/timed-out profile-catalog read
   could produce “The Core projection is unavailable or invalid” as a plain
   composer label. The committed fix uses a standard alert with a read-only
   Retry action and preserves draft/selection. Verify cancellation, partial
   failure, recovery, and stale-result ordering without replaying a turn.
7. **Bookmark reconnection and authority retention.** A prior 16-session limit
   interfered with ordinary long-lived local use. Test durable browser binding,
   short-lived presenter rotation, multiple tabs, revocation, and restart as
   separate concerns, without restoring a conversation cap.
8. **Intentional validation fixture.** System Runtime Probe was deliberately
   used to test plugin validation. Keep it available for development; do not
   delete it or suppress legitimate failures just to make a dashboard green.
   Separate an intentional fixture result from an unexpected production path.
9. **Ownership drift.** Compiled Agentic Engine settings and duplicated settings
   surfaces were removed in favor of plugin declarations and contract-bound
   policy metadata. Fixed action ceilings were replaced where the accepted
   policy allows configuration. Do not restore hardcoded plugin defaults or
   mistake an initial/historical default for an immutable policy maximum.

These are scenario seeds, not a claim that the named old versions are still
installed or that any particular bug is currently reproducible.

## Coverage matrix

Inventory the states and transitions actually supported by the current code.
Record valid combinations, unsupported combinations, and why each test matters.
Use risk-based pairwise coverage plus targeted longer sequences for important
invariants. Do not claim to test an unbounded Cartesian product.

| Axis | Cases to consider where supported |
| --- | --- |
| Node history | Fresh home; migrated home; existing conversations/artifacts; settings from onboarding and later user edits |
| Process/browser lifecycle | Core restart; browser reload/reopen; bookmarked URL; multiple tabs; binding revoked/expired; pending reads during restart |
| Plugin sources and paths | Explicit roots; sibling repositories; nested catalog roots; moved/missing paths; disabled sources; duplicate/conflicting identities; local/private/official registry paths without unsolicited egress |
| Release identity | Discovered/installed/activated/loaded differences; compatible upgrade; changed schema; stale settings binding; same version with different bytes; missing required runtime |
| Configuration | Managed versus custom settings; preserved overrides; missing credential reference; changed connections; compatible versus incompatible target changes |
| Authorization | Missing, pending, active, revoked, stale, and expired where admitted; approval while reads are pending; revocation during work; selection changes after review |
| Models and profiles | Every supported embedding-selection entry point; provider/model/profile switch; historical data; vector-dimension change; known text-only or image-capable model; unknown metadata |
| Maintenance | No work needed; rebuild needed; queued/running/partial/completed/failed/unknown/abandoned; obsolete generation; duplicate operator requests; interrupted restart; cancellation if admitted |
| Retrieval | Empty index; previous usable generation; new generation promotion; incompatible vectors kept separate; text/image records; query reads cause no index mutation |
| UI projections | Loading versus error; no pending permissions; actionable deep links; health versus operational scope; late responses; stale selections; dialog reopen; recovery without page reload |

Include targeted sequences such as:

- Upgrade → old settings binding → old grant → restart → inspect and repair.
- Reindex → permission revoked → response lost → restart → explicit recovery.
- Change embedding target → old vectors remain → late old completion arrives →
  prevent incorrect promotion → build and query the correct generation.
- Move or lose a configured source → load failure → restore through the normal
  lifecycle → verify exact identity and dependent readiness.
- Grant permissions while a status read is pending → reject the stale response
  → update conversation, permissions, and maintenance views consistently.
- Cancel a catalog read while conversation reads succeed → retain draft and
  selected profile → retry only the read → remove the warning on recovery.

Do not fabricate support for combinations the contracts exclude. Record those
as not applicable and test their explicit refusal when important. Prioritize
boundaries with potential data loss, unintended egress, repeated effects, stale
authority, or a user unable to recover.

## Investigation and implementation loop

1. Record the current commit and dirty tree, configured topology, live service
   ownership, and exact plugin coordinates needed for the first scenario. Inspect
   current source/tests before deciding that a historical failure still exists.
2. Trace a small set of real workflows end to end: configuration or upgrade,
   binding resolution, permission review, maintenance planning/admission,
   execution/checkpoint, generation publication, query, and UI refresh. Mark
   each ownership boundary and its invalidation signals.
3. Create a disposable reproduction with deterministic provider fixtures for
   network/effect failures. Use actual supported plugin implementations and
   lifecycle operations in the integrated rehearsal; mocks alone cannot prove
   release/settings compatibility. Never patch an installed immutable release
   in place to make the scenario pass.
4. Preserve the failure's safe evidence and add a focused regression once the
   behavior is understood. Fix the responsible owner with the smallest change.
   Reproduce the original sequence and adjacent negative/recovery cases.
5. Run focused backend, boundary, and frontend interaction checks for the paths
   changed. Choose current commands from repository configuration and docs.
   Avoid exhaustive suite runs after each edit.
6. Once the slices work, run a complete disposable integrated rehearsal of the
   covered workflow. Compare durable events, current bindings, API projections,
   and the actual rendered recovery experience, including reopening/restarting.
7. Review the final diff and report what is fixed, what was verified, what is
   intentionally refused, and what remains untested or blocked.

Maintain a small scenario ledger: ID, initial state, transition/trigger,
expected owner and behavior, actual result, evidence location, regression test,
and final status. Distinguish pass, reproduced failure, fixed-and-verified,
not applicable, and untested/blocked. Logs and fixtures must be sanitized.

Use explicitly chosen disposable ports and track any processes you start. Stop
only those processes and clean up owned resources. Do not leave a Core process
occupying the user's port or kill an existing service to free it. The user's
development setup has used Shell 5173, Core 8774, and Registry 5179; inspect rather
than assuming these are free or still current.

Do not rebuild release artifacts, repin dependent repositories, regenerate
compatibility locks, or create canonical release evidence during this loop.
Commands expected to exceed ten minutes need the explanation and explicit
approval required by AGENTS.md. Release qualification is a separate gate after
focused tests and the disposable rehearsal pass, with user-approved scope and
duration. An R&D success is not production qualification.

## Starting points, not an exhaustive reading list

Use the [plugin workspace guide](plugin-workspace-and-local-registry.md) for
explicit source roots and normal local lifecycle operations. Use the current
[test tiers](../../tools/repository/test-tiers.toml),
[Shell development guide](../../shell/web/README.md), and package scripts to
select commands. Paths below are navigation aids; recheck them in the new tree.

| Boundary | Source / focused tests |
| --- | --- |
| Release/settings bindings | `branespace/app/services/extensions/management/settings/commands.py`; `branespace/app/services/extensions/runtime/loading/contribution_publication.py`; `tests/integration/extensions/settings/test_plugin_settings_release_review.py`; `tests/integration/extensions/lifecycle/` |
| Maintenance and authority | `branespace/app/services/relevance/maintenance/`; `tests/integration/relevance/maintenance/`, particularly route currentness, authorization ceremony, generation currentness, reindex, and indexing-attention HTTP cases |
| Embedding and multimodal input | `branespace/app/services/models/embedding/`; `tests/integration/models/embedding/test_embedding_dispatch_checkpoint.py`; `tests/integration/relevance/context/test_multimodal_embedding.py` |
| Operational failures | `branespace/app/services/operational_failures/`; `branespace/kernel/services/status/operational.py`; `tests/integration/substrate/operational_failures/` |
| Persistence and HTTP projections | `branespace/data_layer/sqlite/relevance/projections/`; `branespace/surfaces/http/features/relevance/relevance_federation/`; `tests/integration/relevance/federation/` |
| Browser authority | `tests/integration/governance/authority/`; `shell/web/src/bridge/authority/trustedShellSession.ts` |
| Shell setup and recovery | `shell/web/src/host/indexing/`; `shell/web/src/host/permissions/`; `shell/web/src/host/operational/`; `shell/web/src/host/system/modules/`; their interaction tests |
| Conversation reads and refresh | `shell/web/src/modules/agentic/profiles/`; `shell/web/src/modules/agentic/semantic/`; `shell/web/src/modules/agentic/workspace/`; related interaction tests |

Read architecture checks for each changed boundary. Existing tests and earlier
reported passes are useful starting points, not evidence that the current
matrix has been executed.

## Completion criteria

- Concrete failures found in the covered workflows are fixed at the correct
  owner, with focused regression and recovery evidence.
- Upgrades, permissions, maintenance, and their UI projections agree on the
  relevant identities and state, while retaining their distinct meanings.
- No hidden retries, silent grants, lost history, mixed vector generations,
  blanket settings migration, or plugin-specific behavior in the wrong layer.
- The bounded matrix and exact commands/results are recorded. Claims do not
  extend to untested combinations or release qualification.
- The actual user-facing flow is usable: messages explain the problem, identify
  what needs attention, offer the correct action, and clear when resolved.
- Disposable resources are cleaned up; the user's running services and saved
  work remain under their control. Summarize any decision or approval still
  needed rather than hiding the gap or stopping at a broad audit proposal.
