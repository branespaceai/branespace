# Existing Agent profiles as router destinations

Status: owner-approved, 2026-10-15. R&D design; this document is not
architecture authority. ADR-171 owns routing admission. ADR-134/135 retain
conversation and trusted presenter ownership; ADR-159 retains function-tool
execution and explicit profile upgrades.

## Observed gap

The Shell presents both workspace-v5 and function-tool profiles as **Agent**.
Routing choices admit only Basic Inference and function-tool profiles. A saved
workspace-v5 Agent with native Web search and image generation is consequently
absent from both destination selection and fallback, despite being supported as
a directly selected Agent. Editing its purpose description cannot add tools to a
Basic Inference destination.

The examined local instance has one active workspace-v5 Agent with both native
tools selected. Its most recent routing receipt selected Basic Inference, and
that turn completed through the model-only execution path. The actual remote
tool task has not been replayed as part of this investigation.

The current Agent was created on October 12. Its retained headers, including
deleted records, do not contain the setup used about ten days earlier. Git's
October 3 snapshot already restricted routing to Basic Inference and function-tool
Agents; the October 13 storage refactor retained that filter. An earlier
function-tool Agent is consistent with the reported working experience, but
the available history does not establish which profile was used then.

## Approved bounded change

Amend ADR-171 to admit the existing
`agent.run.composition_preset.sequential_trusted_host.v5` family in addition to
the two currently admitted families. Preserve its exact saved execution
profile, engine, inference model, computer, Memory and native Web/image tool
selections. This is eligibility for explicit selection, not permission or a
profile migration. Earlier sequential families and recursive routing remain
outside the supported set.

Routing profiles continue to save a finite set of exact family/id/revision
targets. Destination and fallback lists show eligible Agents consistently.
Saving or refreshing a routing profile never inserts a destination, changes a
target revision, copies a grant or executes a request automatically.

After classification, the host hands workspace-v5 targets to the existing
ordinary sequential conversation submission path. It retains the exact trusted
presenter, captured Run limits, conversation busy fence, routing receipt and
idempotent acceptance. Function-tool targets keep their existing tool-catalog
preflight and submission path. No new engine, model facade, generic dispatcher
or direct plugin invocation is introduced.

The ordinary workspace path also requires its conversation-authority companion.
The host uses the same same-plugin, exact-model/default, unambiguous-provider
resolution as the Shell and captures the companion's exact record. Ordinary
admission rechecks it and its authority. Its model never replaces the Agent's
saved model, and no companion is created or granted by routing.

The selected target must pass its ordinary exact profile and execution
permission checks. Only valid classifier uncertainty can use the explicit
fallback; denial, timeout, unavailable tools and uncertain dispatch cannot.
Router disclosure remains distinct from target effect authority. Native tools
keep their existing per-effect permissions and result custody.

## Alternatives and verification

An explicit v5-to-function-tool upgrade is already permitted by ADR-159, with
a fresh snapshot, exact predecessor and permission review. Requiring that
conversion merely to select an Agent in a router adds an unrelated setup step;
automatically converting it would change execution semantics and authority.
Admitting the supported existing family preserves the user's actual selection.

The owner approved this change on October 15; ADR-171 and the reciprocal
ADR-134/135 metadata record the amendment. Focused checks cover saved Agent choices and
fallback, ordinary native-tool dispatch, unchanged existing families, changed
or deleted revisions, permission denial, cancellation, duplicate submission,
busy conversations and uncertain outcomes. A disposable end-to-end rehearsal
uses deterministic model/Web/image fixtures and normal permission review.
Real provider calls and changes to the owner's saved router or grants remain
separate explicit actions. Release qualification remains separate.

## Implementation and focused verification (2026-10-15)

Implemented the admitted family in canonical candidate validation, configuration
choices, HTTP and Shell contracts, permission-review links, ordinary native
submission and atomic routing receipt linkage. The ordinary native path retains
the exact Agent model and tools, presenter, response operators, computer allowance
and delegation lifetime. Function-tool read delegation remains limited to its
existing execution family.

The following commands ran from the repository root unless stated otherwise:

```sh
.venv/bin/python -m unittest tests.integration.agents.routing.test_native_destinations -q
.venv/bin/python -m unittest tests.integration.agents.routing.test_profiles tests.integration.agents.routing.test_submission tests.integration.agents.routing.test_web_handoff tests.architecture.conversations.test_accepted_profile_routing_adr -q
.venv/bin/python -m unittest tests.integration.agents.routing.test_profiles -q
.venv/bin/python -m unittest tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries tests.architecture.conversations.test_accepted_profile_routing_adr -q
.venv/bin/python -m tools.repository.test_tiers validate
```

The new native tests passed **9/9**. The existing routing/ADR group passed 39
checks and exposed 13 fixture-setup failures: the profile tests initialized raw
SQLite without the current selected-storage admission. Updating that fixture to
use `initialize_selected_core` made the affected **13/13** pass; production
storage admission was not relaxed. The import/layout/routing ADR group passed
**67/67**. HTTP fixtures requiring local sockets ran outside the shell sandbox.

From `shell/web`:

```sh
npm run test:interaction -- src/host/system/profiles/routing/routingProfiles.interaction.test.tsx src/bridge/routing/routingProfileClient.test.ts src/bridge/routing/routingRunClient.test.ts src/host/system/profiles/routing/RoutingDestinationReviews.interaction.test.tsx src/modules/agentic/routing/composer.interaction.test.ts
npm run typecheck
```

All **132** UI/bridge checks and TypeScript checking passed. Ruff check and
format checking passed for the 12 changed Python files. The structure checker
passed for all 13 affected source/test directories. Test-inventory discovery
confirmed exactly ten added tests, with the remaining inventory matching the
previous manifest; this is inventory validation, not execution of the full suite.

The five targeted `ProjectMetadataTests` checks for core ADR sections, references,
accepted spine membership/completeness and reciprocal amendment metadata passed
four checks. `test_adrs_have_valid_dates_core_sections_and_statuses` found an
existing missing `Context` heading in unchanged ADR-175, also present at HEAD.
The routing amendment's own invariant and reciprocal metadata checks passed.
The exact metadata command was:

```sh
.venv/bin/python -m unittest tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_contains_only_accepted_adrs tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata -q
```

The complete disposable rehearsal ran:

```sh
PYTHONPATH=. .venv/bin/python /private/tmp/branespace-router-native-rehearsal.py
```

It used a fresh SQLite home, normal saved-profile commands and permission review,
an authenticated presenter, HTTP routing submission and the production Agent
engine. Deterministic local providers returned synthetic forecast and image data.
The completed turn invoked `profile.route`, `web.search`, then `image.generate`,
and published one PNG attachment whose bytes were read back through the ordinary
artifact service. Repeating the submission reused the accepted turn without a
second classifier invocation. Results, script, image and earlier fixture-failure
diagnostics are retained under `/private/tmp/branespace-router-native-20261015/`.

No real weather/model/image provider was called, and no saved development profile,
grant, prompt or live Core process was changed. The running development Core needs
a normal restart to load the backend change. The owner can then add the existing
Agent as a destination, describe its Web/image use, optionally choose it as the
uncertainty fallback, and review access before explicitly retrying the prompt.
Fallback does not override a successful classification to another destination.
Exhaustive suites, release qualification and release artifact construction were
not run for this R&D slice.

## Native destination permission dialog repair (2026-10-15, R&D)

The live router opened a nearly empty details dialog for a workspace-v5 Agent:
the shared details component mounted permission panels only for Basic Inference
and function-tool profiles. The native Agent had a review link but no panel.
A focused test reproduced that missing panel before the change.

The details dialog now uses the existing ordinary-conversation companion resolver,
authority selection and authenticated authority operations. It displays every
required model, context, Memory and native-tool recipient, with explicit Allow
and return actions in the shared footer. Text and selected-file reviews retain
their separate execution scopes when returning to the router. This wires existing
authority; it does not amend the ADR, convert a profile, submit a prompt or grant
access on opening the dialog.

The panel rechecks the saved revision and full selection before permission changes,
checks the displayed binding/scopes again, and reads back the outcome. Changed
recipients, incomplete reviews, cancellation and uncertain mutations cannot become
successful review results. Catalog and authority reads have separate bounded
deadlines. The user must explicitly initiate any permission change.

From `shell/web`, these checks passed **51 interaction tests** and TypeScript:

```sh
npm run test:interaction -- src/host/system/profiles/runs/AgentProfileAccess.interaction.test.tsx src/host/system/profiles/runs/BasicProfileAccess.interaction.test.tsx src/host/system/profiles/routing/RoutingDestinationReviews.interaction.test.tsx
npm run typecheck
```

The running development Shell was reopened through the router's normal review
button. It displayed six actual permission requirements and an enabled Allow
action. Read-only inspection and return navigation passed; no live grant or
provider invocation was performed. Grant/readback, selected-file scopes, focus
return, stale revisions, ambiguous companions, incomplete tool grants, slow reads
and uncertain outcomes were exercised with disposable interaction fixtures.

From the repository root:

```sh
.venv/bin/python -m unittest tests.architecture.shell.test_invocation_boundaries tests.architecture.shell.test_contract_boundaries
git diff --check
```

The architecture command passed 11 checks and failed two unchanged baseline
checks: the authorization-source allowlist omits `storageSetupAuthority.ts`, and
the permission-probe wording check flags three existing files. Substituting the
unchanged HEAD source map reproduced both failures identically. They were not
relaxed as part of this repair. The structure checker passed the changed `runs`,
`routing` and `host/permissions` directories. The broader `profiles` scan found
an unchanged 1,023-line `FunctionToolProfileEditor.interaction.test.tsx`, also
1,023 lines at HEAD. Diff checking passed. No exhaustive suite, backend behavioral
suite, real-provider run or release qualification was performed for this repair.

## Text and selected-file permission repair (2026-10-15, R&D)

A live routed weather/image request selected the correct native Agent, then
failed before its first model call with `conversation_context_unavailable`.
Read-only inspection through the development home's admitted Oracle storage
provider showed that context selection and history materialization succeeded.
The model, Memory and native-tool grants were active. The missing requirement
was the exact **text-only** conversation-context grant: the owner had approved
the contextual file-message scope, whose UI misleadingly said **Text and
selected files** without also reviewing ordinary text messages.

Basic Inference and native Agent details now make that combined choice review
both exact scopes. Each conversation requirement is shown separately; shared
recipients are not repeated. Explicit Allow checks the displayed identities,
grants only missing scopes and confirms the complete review after each command.
Identity drift or an uncertain outcome stops the batch without retrying. Existing
file-only grants do not silently become text grants. A caller requesting one
exact Basic input scope continues to review only that scope. Settings details
now use the same fixed action footer as router-initiated reviews, so long lists
cannot push the Allow action out of view.

The router also inspects the selected destination's ordinary authority before
accepting its turn. A missing permission returns a closed, draft-preserving
refusal with a review action; an unreadable authority result has a distinct
message. Neither falls back, replays classification nor creates a failed Agent
turn. The worker still validates exact authority at execution. Function-tool
destinations retain their existing initial-review owner. This implements
ADR-171's existing pre-submission admission requirement; it changes no authority
scope or grant semantics and needs no architecture amendment.

Live browser inspection exposed near-deadline concurrent authority reads. The
combined review now inspects its scopes sequentially, each with its own bounded
budget; a live combined review returned both scopes successfully (about 5.2 and
6.4 seconds for the authority responses). This removes competition introduced by
the combined UI, not a claim that underlying Oracle read latency is resolved.

Verification from the repository root:

```sh
.venv/bin/python -m unittest tests.integration.agents.routing.test_native_destinations tests.integration.agents.routing.test_submission -q
.venv/bin/python -m unittest tests.architecture.conversations.test_accepted_profile_routing_adr tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries -q
PYTHONPATH=. .venv/bin/python /private/tmp/branespace-context-rehearsal.py
```

The routing tests passed **26** checks and architecture tests passed **67**.
The disposable rehearsal first proved that a file-only grant cannot accept a
text turn and that repeating the same request does not invoke classification
again. After explicitly granting text access in the fixture, a new submission
completed ordinary history preparation with real exact-authority revalidation,
then invoked Web search and image generation and returned a readable PNG. The
production Agent used local synthetic providers; no real external provider was
called. Disposable results are under
`/private/tmp/branespace-context-rehearsal-20261015/`.

From `shell/web`:

```sh
npm run test:interaction -- src/host/system/profiles/runs/AgentProfileAccess.interaction.test.tsx src/host/system/profiles/runs/BasicProfileAccess.interaction.test.tsx src/host/system/profiles/routing/RoutingDestinationReviews.interaction.test.tsx src/modules/agentic/routing/composer.interaction.test.ts src/host/system/profiles/functionTools/FunctionToolProfilesPanel.interaction.test.tsx
npm run test:interaction -- src/host/system/profiles/runs/AgentProfileAccess.interaction.test.tsx
npm run typecheck
```

All **116 distinct interaction checks** passed: the five-file run passed 115
checks and found one expectation for the former explanatory wording; the
corrected Agent file then passed all 23 checks. The footer test failed against
the old placement and passed after the repair. TypeScript checking and Ruff
check/format checking of the four affected Python files passed. The structure
checker passed all seven affected source/test directories. Review covered exact
scope selection, partial grants, drift, uncertain outcomes, stale revisions,
slow serial reads, draft preservation, no fallback and no implicit replay.

The development Shell loaded the change and showed the missing text requirement
and visible footer action. The owner chose to apply that consent personally.
No live permission, failed attempt or held prompt was changed by this repair.
The backend preflight is verified in the disposable runtime but is not active
in the development Core. Its existing Oracle binding admits exact source bytes;
activation therefore requires stopping that Core, running the normal
`branespace storage-maintain --home /Users/ivansivak/.branespace-dev` admission,
and restarting its existing development launch. This was not performed while
the owner was using the live permission review. The Shell repair and the missing
consent do not depend on that restart. Exhaustive suites, real-provider execution,
release qualification and release artifacts were not run.
