# Shared context compaction — R&D implementation

2026-10-25. This document records implementation and focused evidence. It is not
architecture authority or release qualification. Governing Accepted decisions
are in the [ADR register](../../adr/README.md): ADR-071/081/131, ADR-095/138,
ADR-105, ADR-097, ADR-159, ADR-137 and ADR-171's router amendment.

Core is `/Users/ivansivak/dev/projects/branespace`; the isolated plugin checkout is
`/Users/ivansivak/dev/branespace-compaction-plugins-2026-10-25`. Both use
`codex/context-compaction`. The main plugins checkout's unrelated work is
preserved. This is source development; no release artifacts or compatibility
pins have been rebuilt.

## Implemented behavior

Basic Inference, the standard Agent, the function-tool Agent and the router
classifier explicitly consume the same `context.compact.v1` contract. The saved
Profile selects the provider. First-run onboarding selects the first-party
provider for its managed Basic and Agent Profiles. LOS construction remains a
separate composition role.

The plugin chooses reduction strategy. Core owns canonical source custody,
exact permission checks, full native request preparation, summary-child
inference, publication and progress. Providers cannot replace those rules or
read arbitrary database rows. Original messages remain canonical; summaries,
coverage and retained settled tool exchanges are private derived branes with
events and typed relations in the selected database.

Standard Agent web, image and computer observations receive host-issued context
handles only after their exact Move is completed and its typed result delivered.
The handle binds the delivered request/result to that Run. Arbitrary transient
text remains protected. A result cannot be promoted to model instructions.
Function-tool proposal/result groups keep their existing host-owned pairing.
Retaining either kind of source requires the exact selected compaction grant,
rechecked inside the source transaction. Pending or uncertain effects are not
eligible sources.

The algorithm measures the entire native request: instructions, current task,
media, tool definitions, pending exchanges and selected historical input. Those
protected fields survive every reduction. It progressively summarizes eligible
settled sources until the complete request fits. A preferred reduction target
cannot reject protected input that fits the actual model capacity. A summary
must reduce the request; it is never recursively compacted or automatically
retried after an uncertain effect.

No fixed turn count or character window selects conversation history. Database
pagination reads all eligible canonical history without loading every body.
Summaries retain exact ordered source coverage and direct summary inputs. Cache
reuse checks source revisions, Profile, model target, compactor release and
settings. Cache lookup loads summary bodies only, including inherited summaries
when the latest generation added none. Publication checks authority within the
same selected-store transaction, before and after the writes.

## Model limits and settings

Provider-reported architectural capacity, running allocation, input limits and
output limits are distinct facts. An unknown fact remains unknown. A matching
connection-specific override takes precedence over a provider/model-only
override; the global fallback is last. These assumptions cannot replace a known
effective provider limit. Router aliases are qualified by the provider and,
optionally, the connection so unrelated aliases cannot share an accidental limit.

System → Modules → Context Compaction exposes these initial values:

| Setting | Initial value | Purpose |
| --- | --- | --- |
| Unknown model context | 32,000 tokens | Last-resort capacity assumption. |
| Per-model overrides | Empty | Provider, exact model/alias, optional connection, token window. |
| Maximum response reserve | 4,096 tokens | Default output allowance, subject to known provider limits. |
| Maximum response share | 50% | Leaves input room for small context windows. |
| Estimated-count margin | 15% | Headroom when token counting is estimated. |
| Reduction target | 70% | Preferred retained input size after reduction. |
| Preparation source budget | 32 MiB | Bounds materialized selected source text per attempt. |

An explicit per-request output allowance is validated rather than silently
clamped. Settings changes invalidate prepared requests and cached generations.
Unchanged recipients, retention and disclosure do not require repeated consent
merely because a numerical limit changed. Changing those authority facts or the
selected provider release still requires an exact review.

OpenAI uses Responses input counting, Anthropic uses Messages counting (reported
as an estimate), Gemini counts the complete GenerateContentRequest, and Ollama
uses a conservative native JSON/template byte estimate. Anthropic's reported
`max_input_tokens` is treated as the shared context window with output reserved.
Ollama pins its allocation and checks the prepared model digest again at dispatch,
including vision. No tokenizer estimate is represented as an exact measurement.

Unsupported accounting is not zero tokens. Progressive reduction can make a
request countable, but dispatch requires a measured or estimated request that
fits. Protected input that cannot fit fails explicitly. A complete atomic tool
exchange that cannot fit the summarizer also fails explicitly; partial proposal/
result pairs are never dispatched. The source budget is not a total-process
memory guarantee: metadata, decoding and serialization also consume memory.
Remote model aliases can change outside Core; local request commitments do not
promise an atomic remote weights revision.

## Router behavior and consent

Each routing Profile chooses its own compactor and one of two strategies:

- **Compact** (default): summarize eligible historical context when necessary.
- **Recent context**: retain a locally selected suffix within an editable token
  allowance (initially 20,000). It omits the old prefix before any remote counting
  or inference, requests no summary grant and performs no summarization.

Recent selection uses conservative local bytes before native accounting. It can
retain less text than an exact tokenizer would permit. The host records omitted
source coverage explicitly; omitted content is never labelled as summarized.
Current intent, classifier instructions and candidate identities stay protected.
The destination prepares its own canonical context using its own Profile.

The router plugin authors classification instructions and passes host-issued
history/task handles. Core owns their placement and exact source material. The
callback cannot replace the task, omit candidates or reclassify through a hidden
second attempt. The preparation deadline is editable on the routing Profile
(initially 300 seconds). An uncertain summary outcome takes precedence over
cancellation and cannot become classifier uncertainty or a fallback decision.

**Save and review access** presents router disclosure, classifier permission and
the router/destinations' exact compaction requirements in one review, labelled by
Profile. Identical grants are committed once; conflicting payloads for the same
identity reject the review. Destination tool and computer approvals retain their
ordinary owners. Review snapshots are rechecked inside the writer. Destination
handoff checks its saved Profile identity and revision, including its compaction
grants. Saving never silently grants unreviewed execution rights.

## Progress and plugin interfaces

Context operations publish content-free durable progress with an event revision.
HTTP exposes it for both accepted turns and pre-routing attempts. The Shell shows
measuring, compaction or recent-context selection and restores the latest status
on refresh. Older snapshots cannot replace newer progress. A pre-routing attempt
does not manufacture an accepted conversation turn. Summary model calls carry
parent lineage and appear once in Run token statistics; missing provider usage
remains incomplete rather than becoming zero.

Model providers register `model_request_preparer` with their `model.infer`
handler. Preparation returns `PreparedNativeModelRequest` from the public
`branespace.plugin_api.model_context` API. Dispatch consumes that exact prepared
request once through `model_native_payload` or
`consume_prepared_model_request`. Counting is a disclosure to the exact model
recipient and requires the same current authority; it is not catalog metadata.

Compactors declare `context.compact.v1` from
`ai.branespace.core.context_assembly`. They receive operation-scoped handles and
callbacks for policy, measurement, source splitting, summary generation,
omission, progress and typed failure. `measure` may return `None`. Callbacks
expire with their operation. The result must preserve ordered coverage except
for the explicitly authorized recent-prefix omission. Failure cannot be caught
by a plugin to manufacture success.

## Adversarial review closeout

| Finding | Correction and regression |
| --- | --- |
| Revocation between currentness check and publication | Authority and source custody checked in the publication writer; rollback regression. |
| Standard Agent downgraded uncertain commits | Unknown summary/publication/use outcomes propagate to the Run; no replay. |
| Anthropic context could double-count output space | Shared-window interpretation with an explicit output reserve. |
| Ollama model changed after preparation | Exact digest checked in plain, structured, tool and vision dispatch. |
| Preferred target rejected feasible protected input | Actual capacity decides admission; target only guides reduction. |
| Cached generation reread raw history bodies | Summary-only cache reads with inherited-summary regression. |
| Stale progress hid newer activity | Durable revision ordering in conversation and routing projections. |
| Summary usage omitted from Run totals | Summary-child lineage joins all five statistics adapters; populated Agent statistics test. |
| Standard native results had no canonical custody | Completed-Move handles, retention revocation and actual computer-effect regression. |
| New routing/captured Profile fields absent from native projections | Normalized columns, exact readback and native schema fingerprints on all stores. |
| Numerical settings invalidated consent | Separate configuration revision and release/authority identity; settings-change regression. |
| Router destination check omitted saved compaction selection | Exact destination Profile identity/revision passed into authority inspection. |
| MySQL aggregate counts arrived as decimals | Normalize native integer counts before the provider-independent usage projection; real native regression. |

## Verification and fresh testing

The focused verification record below uses disposable homes, schemas, local mock provider
servers and staged plugin artifacts. They do not contact paid models or establish
live classification quality, release qualification or provider latency.

### Focused checks, 2026-10-25

Backend commands use `.venv/bin/python -B -m unittest` from Core unless another
working directory is stated. Mounted routing checks set
`BRANESPACE_PROFILE_ROUTER_SOURCE` to the isolated checkout's `profile.router`.
Provider checks set `PYTHONPATH` to Core and the tested plugin, and
`BRANESPACE_REPO` to Core. All paths below refer to the tested working trees.

| Command or test modules | Result |
| --- | --- |
| `tests.integration.models.context.test_first_party_basic`, `test_standard_agent`, `test_agent_runtime` (same package) | 15 passed; installed Basic, standard Agent and function-tool Agent, long history, actual local computer effect, revocation and uncertain outcomes. |
| `tests.integration.agents.routing.test_web_handoff`, `test_submission` | 35 passed; routing through acceptance, authority and effect custody. |
| `tests.integration.agents.routing.test_profiles`, `test_mounted_handoff`, `test_invocation`; `tests.integration.models.context.test_journal`, `test_preparation`; `tests.unit.models.context.test_tool_retention` | 55 passed, 2 PostgreSQL cases skipped in the local run. Both skipped cases subsequently passed against disposable PostgreSQL. |
| `discover -s tests/unit/models/context -p 'test_*.py'` | 41 passed. |
| `tests.integration.substrate.events.test_native_stats.AgentRunUsageTests`; `tests.contract.tools.agent.test_worker_session_v2`; `tests.architecture.capabilities.test_accepted_agent_tools_adrs`; `tests.architecture.conversations.test_accepted_profile_routing_adr` | 63 passed. |
| `discover -s tests -p 'test_*.py'` in each plugin | Context Compaction 12, Profile Router 21, Ollama 154, Anthropic 59, Gemini 57, OpenAI 183 passed (486 total). |
| `test_runtime_provider`, `test_sequential_runtime_provider.SequentialWorkerStrategyTests`, `test_function_tool_runtime_provider`, `test_adapter_seam`, with `agentic_engine/tests` on `PYTHONPATH` | 104 Agent plugin tests passed. |
| `npm --prefix shell/web run test:interaction -- src/bridge/routing/routingProfileClient.test.ts src/bridge/routing/routingRunClient.test.ts src/host/system/profiles/routing/routingProfiles.interaction.test.tsx src/modules/agentic/sessions/activity.interaction.test.ts src/host/system/profiles/runs/BasicProfileAccess.interaction.test.tsx` | 116 passed across five files. |
| `npm --prefix shell/web run typecheck` | Passed. |
| `ruff check --no-cache` on all changed/untracked Python source | Passed: 252 Core files and 54 plugin files. |
| `git diff --check` in both repositories; `zsh -n` on all three fresh launchers | Passed. |

Native checks used explicitly provisioned disposable fixtures and removed them
afterward. `tests.integration.models.context.test_native_journal` passed its
publication, rollback, deletion, cache, Profile and catalog contracts on
PostgreSQL (7), Oracle (8), MySQL (8) and SQL Server (8). The same SQLite journal
contract passed in the Core group above. The new summary-child usage regression
passed separately on all five stores: SQLite in `AgentRunUsageTests`, PostgreSQL
in `tests.integration.substrate.events.test_postgresql_native_stats`, and the
other three through `NativeCatalogContract`. It checks duplicate lineage,
unreported calls and untrusted sources. SQL Server and MySQL fixtures used TLS.

The mounted-classifier handoff fixture uses synthetic destination Profiles and
stubs their execution-authority check; it verifies routing, progress and canonical
acceptance. Exact destination Profile/revision authority and actual worker
execution are covered separately by the submission, hosted-handoff and installed
engine tests. This is focused composition evidence, not a claim that a single
test runs every provider and consumer combination.

Logs are retained locally under `/tmp/context-*.log`,
`/tmp/compaction-plugin-*.log`, `/tmp/agent-context-final.log` and
`/tmp/compaction-shell-final.log`. Earlier failing logs preserve debugging
evidence; final outcomes above supersede those runs. No compatibility lock,
release bundle or canonical qualification evidence was generated.

### Architecture checks reconciled, 2026-10-25

The three originally reported failures in `test_trusted_local_architecture.py`
are resolved. Two duplicated scans treated canonical conversation identifiers
as evidence of unauthorized model storage. The base commit produced 215
file/identifier matches; the compaction branch added one router-context match.
The third scan mistook the managed recipient's `model_authority_scope` field
for a new authority surface. The earlier description of every finding as
unrelated was therefore too broad.

The guards now follow the Accepted ownership boundaries: generic model services,
domain contracts and SDK contracts remain free of conversation identities;
canonical conversation consumers may reference them. Repository-wide checks
for implicit model defaults, undeclared catalogs and prompt/output stores remain.
The Shell filter admits only the exact managed recipient schema and field
declarations/reads in its four projection files. HTTP routes, authority request
fields, transport strings, function calls and similarly named symbols remain
checked. Negative cases verify those protections.

The wider model-inference architecture suite exposed four more pre-existing
checks and one expectation missing the prepared-request dispatch arguments.
These are also reconciled: all selected-store diagnostic/statistics projections
remain read-only; snapshot role metadata does not authorize importing or
executing a provider; artifact-change tests use declared runtime artifacts;
and Shell fixtures use synthetic provider identities. The typed model sink
explicitly requires prepared native bytes and current authority/connection
checks. No application runtime behavior changed in this reconciliation.

`.venv/bin/python -B -m unittest discover -s tests/architecture/models/inference
-p 'test_*.py'` passes all 55 checks, including the new negative cases.
`tests.integration.onboarding.test_upgrade_recovery.OnboardingUpgradeRecoveryTests.test_inventory_detects_same_manifest_with_different_activated_artifact`
also passes using the isolated plugin checkout. Final logs are
`/tmp/model-architecture-reconciliation-final.log` and
`/tmp/model-architecture-artifact-fixture.log`. Earlier baseline evidence remains
in `/tmp/context-architecture-baseline.log` and
`/tmp/model-architecture-additional-baseline.log`. The complete repository suite
and release qualification were not run.

The affected Shell fixtures now include an activated synthetic compactor, exact
saved Profile selections and explicit wizard selection during creation. Synthetic
model-provider identities replace concrete first-party identities in these
provider-independent tests. The following command passes 64 tests across five files:

```sh
npm --prefix shell/web run test:interaction -- \
  src/host/system/composition/SystemSurface.interaction.test.tsx \
  src/host/system/composition/SystemProfileSelection.interaction.test.tsx \
  src/host/system/composition/SystemProfileMutations.interaction.test.tsx \
  src/host/system/composition/SystemRuntimeRecovery.interaction.test.tsx \
  src/host/system/composition/SystemProfileConfiguration.interaction.test.tsx
```

`npm --prefix shell/web run typecheck`, Ruff check/format checks on the affected
Python files, and `git diff --check` pass. The skill's structure checker passes
for `tests/architecture/models/inference`, `tests/support/architecture` and
`shell/web/src/host/system/composition`; no directory entry or limit exception
was added. UI and typecheck logs are `/tmp/model-architecture-shell-fixtures-final.log`
and `/tmp/model-architecture-typecheck-final.log`.

### Existing structural findings

The structural checker reports six pre-existing Core package layout violations
(`__main__.py` mixed at the package root; entry counts in `app/runtime`,
`app/server/features`, `app/services`, `data_layer/sqlite` and `kernel/services`).
The plugin-catalog scan reports 98 legacy/generated violations, none under the
new `context.compaction` plugin. Three touched source/configuration files were
already over 1,000 lines and did not grow: `plugins/core.models/plugin.json`,
`agentic_engine/tests/test_deployment_fixture.py` and
`agentic_engine/tests/test_sequential_runtime_provider.py`. No new source file
exceeds the limit. These reports are not a waiver or a repository-wide structural
compliance claim.

Fresh launchers live in `/Users/ivansivak/dev/branespace-fresh-2026-10-24` and point
to the two source checkouts above. The `instance` home stays absent until the user
starts setup. Database selection remains part of onboarding; no SQLite instance
is pre-created. The existing development home is not reused.

The approved directory exceptions remain Core `kernel/domain` at 18 entries and
the plugin catalogue at 56, with review on 2026-11-01. Existing unrelated layout
and file-size violations are reported separately; no new limit exception or
legacy grandfathering is implied.
