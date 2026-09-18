# Resilient Agent Tools, Remote MCP, And OAuth Implementation Plan

Date: 2026-09-04

Status: non-authoritative R&D implementation plan

Architecture authority is now the jointly Accepted ADR-159 and ADR-160 and
only their exact declared companions. This implementation plan remains
non-authoritative; its sequence and historical review checkpoints cannot widen
those decisions.

## Current R&D checkpoint — 2026-09-09

The source work now includes MCP and typed-tool execution, OAuth setup and
recovery, retained Memory/computer/image/Web/artifact roles, and CLI/HTTP/Shell
controls. Explicit MCP consent supports one call, one conversation, or the
selected Profile, with durable inspection and revocation. Finite typed-read
inputs now pass through normal conversation preparation and initial consent.
See [the user and SDK guide](agent-tools-and-mcp.md).

The combined disposable conversation rehearsal passed: one finite typed read
and two MCP calls, seven real Moves, one MCP operation prompt, and canonical
conversation output. Separate real-worker checks cover finite-set rejection,
remembered Web/CLI consent and revocation. The latest focused verification
includes 44 Shell approval/control checks, 32 contract checks, Shell and docs
TypeScript checks, Ruff over 245 changed Python files, and the repository
architecture guard. Inventory discovery now records 9,130 tests in 983 modules;
this is discovery, not execution of the full suite.

The final real-interface regression also passed (three checks, 136.176 seconds):
the empty optional read input, a second conversation reusing the same Profile's
MCP approval with zero operation prompts, and the ordinary hosted HTTP worker
flow. This caught and corrected an internal empty-tuple/JSON default mismatch
before completion. The exact command was:

```sh
.venv/bin/python -B -m unittest -v \
  tests.integration.agents.function_tool_preparation.test_delegated_coordinator.ReadRequestInputShapeTests \
  tests.integration.agents.function_tool_preparation.test_remembered_coordinator.RememberedCliCoordinatorTests.test_profile_choice_is_reused_by_a_new_run_in_another_conversation \
  tests.integration.agents.function_tool_preparation.test_web_controls.FunctionToolWebHttpWorkerTests.test_hosted_endpoint_completes_the_real_model_tool_model_worker_flow
```

Explicit response construction is implemented under the bounded ADR-159/125
amendment. CLI and Shell select the stack before initial consent. Actual
operator filtering, required-operator failure, zero-stage publication, and
HTTP submission with signed consent pass disposable real-worker checks. The
combined Memory/MCP/constructed-publication scenario passes in 284.825 seconds.
It verifies fresh durable Memory lineage before releasing response text.
Failure withholds the turn's output while retaining the completed Run; saved
responses cannot replay construction.

The final architecture check passes all 37 tests across Accepted Agent Tools
ADRs, service/CLI boundaries, and repository policy. The explicit layout
inventory now includes both this work and the existing Memory/relevance owners;
transport-neutral DTOs may reference kernel contracts. Ruff passes for all
253 changed Python files. Shell TypeScript and the focused filter/Profile/
bridge tests pass (16 checks across three files). The final real-operator and
withholding regression passes both checks in 119.060 seconds:

```sh
.venv/bin/python -B -m unittest -v \
  tests.integration.agents.function_tool_preparation.test_constructed_turn.ConstructedFunctionToolTurnTests.test_selected_operator_filters_the_actual_tool_answer_before_durable_publication \
  tests.integration.agents.function_tool_preparation.test_constructed_turn.ConstructedFunctionToolTurnTests.test_required_filter_failure_withholds_output_and_preserves_successful_run
```

The testing home has a private stopped-home byte-copy backup whose 380 file/link
entries match an unchanged source manifest. This is R&D recovery material,
not a qualified backup artifact. Paid model calls, dependent compatibility
pins, release builds, and canonical qualification are outside this closeout.

### Development activation and handoff — 2026-09-09

The task is integrated into the normal Core, Engine, OpenAI, and Ollama `main`
checkouts. Core implementation is `5c2ff3d6`; the final compatible development
providers are Engine `0.3.20` (`15eb743`), OpenAI `0.1.27` (`bc0c0c4`), and
Ollama `0.1.13` (`9533f93`). Activation rejected changed runtime contents under
the previous versions, so these three source versions were incremented through
ordinary local lifecycle replacement. Seven focused manifest/registration
checks and Ruff pass; no frozen compatibility or qualification file was repinned.

The stopped `~/.branespace-testing` home was migrated from 42 to 53 migrations.
Its verified private backup is
`~/.branespace-testing.backup-before-mcp-20260909`. The existing development
home was not migrated. The testing home now loads ten runtimes with 27 active
providers, zero runtime-loading failures, and a healthy Core status. This
includes MCP Connections, MCP Gateway, Core OAuth authorization, the installed
public-text filter, and the existing model, Memory, spatial, and Mac providers.

Core runs on `127.0.0.1:8774`, the Vite Shell on `127.0.0.1:5173`, and the local
development Registry on `127.0.0.1:5179`. The existing Mac provider catalog is
also an explicit source root. Browser inspection confirms active command
authority, preserved existing Profiles, MCP setup, OAuth connection creation,
and the Agent-with-tools editor. No sample remote connection or OAuth account
was created. Real-service authorization and tool behavior remain the owner's
manual R&D testing; the automated OAuth/effect scenarios use disposable fixtures.

## R&D Progress — 2026-09-06

Work is isolated on `codex/mcp-tools` from Core `8552351a`, leaving the current
checkout and installed homes available for session/embedding retests.

- Phase 0: joint architecture acceptance complete. The two concise decisions,
  exact mechanical companions, ten frozen package/component coordinates,
  canonical/PKCE/endpoint vectors, reciprocal amendments, stable computer
  selection, Current Decision Spine, and security disclosure are aligned.
- Phase 1 foundation: the bounded argument/schema dialect, ordered model
  definitions and transcript frames, both tool-aware model envelopes, and both
  MCP envelopes are implemented. Six exact inert packages are present beside
  the unchanged existing packages. Four contract API leaves and the inert
  contribution API leaf are available.
- Typed projection and policy declarations now stage and publish with exact
  provider/package/artifact evidence. Steward and provider declarations remain
  independent; the read-only join becomes unavailable when its steward is
  disabled. The source-only catalog caller becomes eligible only after its own
  activation and never acquires invoke authority. Generic invocation/tracing
  rejects the MCP/OAuth operations; manifests and the capability registry reject
  a provider or static requirement for the providerless host gate.
- Focused verification: 207 tests passed (95.355 seconds), including the new
  validators, generic-path exclusions, packaged runtime activation/disablement,
  preserved model/embedding/native package identities, existing native-tool
  selection, ADR checks, and repository architecture policy. The relocated
  native registration methods retain identical ASTs and both existing native
  roles stage without invocation. Ruff and architecture checks pass.
- Inventory validation discovers 8,069 tests in 847 modules; this is discovery,
  not execution of the complete suite. The explicit inventory and its structural
  test now agree, including the previously stale baseline counters.
- Mechanical integration clarifications preserve the existing durable scope
  hashing algorithm, fix exact typed projection and per-model compatibility
  record shapes, and derive provider-policy release commitments in Core. No
  frozen public capability-package bytes were changed.
- Scope-free saved binding records and ordered roots, the distinct model/tool/
  MCP/v3-context authority scopes, exact Run/worker leaf-consumer records, and
  finite approval/delegation state rules are implemented. Operation approval
  events preserve their complete closed content-free records. Migration 0043
  adds a replayable approval projection and initial approval brane; restart,
  rebuild, stale-writer CAS, exact idempotency, single pending approval, rollback
  and live-parent checks pass on disposable databases. Approval consumption is
  restricted to an exact atomic invocation reservation.
- Schema and migration verification ran 47 focused tests: 46 passed initially;
  one historical migration-0035 assertion was already one migration behind and
  now uses the actual remaining count. Its focused rerun passed. No installed
  database or home was migrated.
- The additive v2 binding, runtime requirement, explicit worker-facet opt-in,
  public worker API, and spawned-worker protocol are implemented. Core keeps
  successful result material and the ordered transcript private; the Engine
  receives identity-only proposal/result/transcript handles. Each subsequent
  model disclosure consumes a fresh destination-bound release seal. Argument
  substitution, forged/cross-Run handles, correlation reuse, malformed callback
  frames, worker loss, and budget exhaustion fail closed. Existing v1 profiles
  and retained native callbacks preserve their contracts. New profiles are not
  yet published as runnable profiles.
- Worker verification: 26 protocol/session tests and 18 existing worker facet,
  bootstrap, computer, and terminal tests passed. A broader focused run passed
  153 of 154 checks; its architecture-ledger assertion observed a concurrent
  registration-module cleanup. After completing that cleanup and removing the
  module's size exception, all eight architecture/facet rerun checks passed.
  Architecture guard and Ruff on changed Python files pass. A wider Ruff read
  reports seven existing findings outside this change. That inventory found 8,098 tests
  in 851 modules. A disposable worktree Python environment ensures isolated
  child workers import this worktree rather than the original main checkout.
- The exact Web operation-decision proof now verifies its independent MAC
  domain, prepared request/rendering, session, Origin, actor, authority and
  lifetime. Nonce consumption and the bounded approval CAS share the presenter
  lock; concurrent replay and a lost response after commit cannot reuse consent.
  The existing presenter proof and controlling-terminal branch remain distinct.
- The transaction journal now joins the approved request to presealed scopes
  and the finite Run requirement. It atomically reserves call/byte budgets,
  creates the running tool Move, records replayable content-free intent and
  causal brane/relation, consumes approval and creates the private invocation
  seal. A seal is exposed to its host owner only after commit and exact readback.
  Dispatch marker consumption is one-use. Known settlements and completed Moves
  commit together; confirmed-effect failure stops later calls. An unresolved
  dispatch survives database reopen with Job/Run/Move still running and no
  settlement or reconstructed seal. UTC and monotonic deadlines both apply.
- This slice passed 28 presenter checks, 34 approval/reservation regression
  checks, and 32 final focused checks after deadline and immutable-argument
  hardening. The final run includes the real presenter-to-journal path, known
  failure followed by another call, rollback, post-dispatch restart, exact
  schemas, architecture, and representative migration-0008 upgrade. Migration
  0044 adds only canonical invocation-ledger indexes. Changed-file Ruff and the
  architecture guard pass (3,037 source files, 431 packages, 341 warnings).
  Inventory discovery is now 8,125 tests in 854 modules, not a full-suite run.
- The dedicated local typed-tool admission service now joins the sealed v2
  binding to live Job/Run state, exact Agent worker/release and model consumer,
  registered providers, source packages, runtime sidecars, independent policy,
  per-model compatibility, and all three exact durable grants. Low-risk tools
  require an explicit leaf grant on this path. It derives the finite consumer
  requirements only after those checks and rechecks admission before reservation,
  dispatch marking, and model disclosure. The journal exercises the real grant
  gate: revocation before reservation leaves no tool Move; revocation after
  reservation blocks dispatch and permits a known no-effect terminal fact.
- This admission slice passed 26 focused tests (101.602 seconds), including the
  ten new transaction/admission tests, packaged contribution regression, and ADR
  and repository architecture checks. Changed-file Ruff and the architecture
  guard pass (3,039 source files, 431 packages, 341 warnings); no exception
  allowance increased. Inventory discovery is 8,135 tests in 855 modules.
- Registered local execution now exercises an exact context-free, secretless,
  read-only handler with the sealed Agent caller and registered contract. The
  dispatch marker is committed and read back before the handler runs. A host
  reader interprets that exact contract's settlement evidence. Private response
  projection and transcript validation finish before durable settlement, and
  opaque handles become visible only after settlement is acknowledged. Unknown
  or malformed provider evidence leaves the running prefix unresolved without
  a retry. A lost settlement acknowledgement preserves the canonical known
  fact while erasing unpublished result material.
- Known failures permit a fresh approved proposal when recovery allows it.
  Disablement applies to the exact tool in both custody and the durable ledger.
  Model release checks every actual successful result source; a revoked tool
  with only failure evidence does not block unrelated work, while revocation
  still withholds successful private results from that source.
- This slice passed 52 final focused regression tests (277.905 seconds), plus
  29 architecture/contract checks (11.174 seconds). Coverage includes real
  registered execution, grant revocation, known failure and a subsequent call,
  dispatch and settlement acknowledgement loss, and private result custody.
  Changed-file Ruff and the architecture guard pass (3,041 source files, 431
  packages, 341 warnings); no exception allowance increased. Inventory discovery
  is 8,151 tests in 856 modules, not execution of the complete suite.
- The isolated Agentic Engine source now declares both exact function-tool
  worker facets and the two tool-aware model consumer packages. Its separate
  worker-only v2 entrypoint shares the native strategy through explicit model
  callback branches. Proposals pass unchanged to Core; known failure can lead
  to repair or another call; disabled tools remain unavailable. The Engine
  retains only public handles and closed observations, carries the same private
  transcript selector through completion review, and never dispatches a
  finalizer proposal. It preserves Memory, computer, native image/Web, and
  workspace callbacks. Existing v1 registration and callback shapes remain.
- Both child and parent v2 protocols now reject retained native/Memory
  callbacks while a function proposal is pending or after a stop observation.
  Final-response model calls remain available after a known stop. This closes
  the continuation gap independently of Engine strategy cooperation.
- Engine verification passed 72 focused tests (57.055 seconds): new recovery
  strategy, actual staged Engine bytes over v2 IPC, private custody, existing
  strategy/worker regression, exact manifest/source checks, and actual plugin
  activation with six worker facets in a disposable home. Core passed 41
  focused protocol, worker, ADR and repository architecture checks (22.534
  seconds). Changed-file Ruff and whitespace checks pass. Inventory discovery
  is now 8,153 Core tests in 856 modules. The Engine release baseline and frozen
  qualification inventories remain deferred: one attempted focused selection
  belonged to a class whose setup requires the frozen non-worktree checkout,
  and it rejected this R&D worktree before executing that proof. No qualifier
  was bypassed or dependent repository repinned.
- Provider-native adapters now implement both exact tool-aware packages in the
  isolated Ollama and OpenAI repositories. Ollama uses nonstreaming `/api/chat`,
  with an explicit claim for `qwen3.8:27b-mxfp8` and current local
  `tags`/`show`/`tags` custody before disclosure. OpenAI uses fresh Responses
  requests with storage, parallel calls, and reasoning disabled, preserving
  optional arguments through explicit `strict: false`. Its finite claims cover
  the five existing recommended inference model IDs, with literal response
  alias resolutions. Neither adapter infers compatibility from model names or
  account discovery. Both validate definitions/exchange before provider access,
  preserve result trust and host correlation, and reject a whole mixed or
  multiple-call response without returning a native call ID or argument prefix.
- Ollama passed 54 focused tests (8.154 seconds); OpenAI passed 58 (1.416
  seconds), including offline translation, currentness/invalid-input guards,
  closed malformed evidence, registration, legacy inference/native behavior,
  and two stateless requests through the actual transport processes to
  disposable loopback peers. Changed-file Ruff, full provider formatting, and
  whitespace checks pass. Initial failures identified a text/contextual
  validator mismatch and a test-only HTTPS endpoint redirect; both were fixed
  and their exact scenarios rerun. No live model, account credential, installed
  daemon, or release verifier was used. Provider checkpoints are Ollama
  `2a11789` and OpenAI `e47195e`; their frozen release inventories are deferred.
- The additive function-tool preset family now has an event-backed lifecycle
  and a normalized ordered binding projection keyed by preset, revision, and
  ordinal. Migration 0045 retains every old row, stable computer selection, and
  legacy default without inventing selections. Each complete saved binding and
  the binding-set root are revalidated on read. Empty selections are explicit;
  replacement and deletion retain the nonterminal-turn revision fence. A
  targeted replay reconstructs active records and tombstones from closed event
  histories without granting authority or consulting provider availability.
  Parent, child, and event writes roll back together, including replay failure
  inside a caller's transaction. Legacy application reads filter the new family
  before pagination; old mutation composition cannot address it, and neither
  store nor service can make it the legacy default.
- Preset R&D checks passed: 16 focused lifecycle/replay/compatibility tests
  (9.010 seconds), 11 existing storage, HTTP, CLI, and migration checks (84.984
  seconds), and 11 repository/accepted-ADR architecture checks (10.694 seconds).
  The complete initialized-schema assertion also passes (one test, 8.480
  seconds). Changed-file Ruff, formatting, and whitespace checks pass.
  The new test inventory discovers 8,170 tests in 858 modules; this is discovery,
  not an exhaustive run. Mounted-option snapshot admission, new-family public
  commands and readiness, and conversation dispatch are still pending. These
  checks used disposable databases and did not change an installed home.
- The host now issues bounded `agent.tool.options_snapshot.v1` selections for
  the implemented secretless, context-free, local read-only typed lane. Each
  snapshot joins current steward/provider declarations, staged activation
  identity, one exact model/tool compatibility declaration, and a fresh model
  option observation. Resolution compares the mounted and fresh runtime
  contributions under the runtime's operation lifetime fence. Catalog limits
  are 256 options, 2 MiB per snapshot, 16 retained snapshots, and 60 seconds;
  no live snapshot is evicted to admit another. Selection accepts only issued
  IDs, explicit order, and the matching model/contract and preset revision.
  Unknown/duplicate/mixed IDs reject before provider work. Observed source or
  model failure invalidates the snapshot; runtime replacement, closure, or
  expiry cannot reuse it. Empty selection remains explicit. No tool, inference,
  grant, credential, or leaf authority is acquired by inspection or selection.
- Nine catalog scenarios passed with actual staged/activated/mounted fixture
  plugins: the initial seven-test run took 60.853 seconds; two additional
  scenarios plus 13 existing contribution/binding checks passed in 26.832
  seconds. Repository policy and the exact selection-to-persistence scenario
  passed together (two tests, 19.430 seconds); the final bounded-count and
  stopped/source-drift scenarios passed again (two tests, 17.266 seconds).
  Ruff, formatting, and whitespace checks pass. The first fixture run exposed
  noncanonical temporary source paths; resolving those paths restored real
  activation without bypassing it. The inventory now discovers 8,179 tests in
  859 modules. New-family public command/HTTP/CLI/Shell wiring, current mounted
  computer selection on save, and remote/OAuth catalog lanes remain pending.
- New-family transport-neutral profile commands now create and completely
  replace the explicit catalog selection through the actual mounted computer
  resource. They derive the stable selection ID on the host, reject raw saved
  bindings and caller-supplied selection IDs, and recheck the complete model,
  tool, and computer selection after acquiring the database write lock. The
  existing event service owns revision CAS, rollback, and the nonterminal-turn
  fence. Family-filtered reads and tombstone deletion work without a mounted
  runtime; legacy rows and defaults remain isolated. Command origin policy
  runs before catalog or runtime work. This is configuration persistence,
  not runnable-profile or grant admission.
- Six profile-command scenarios and the nine catalog scenarios passed together
  (15 tests, 132.829 seconds). The final origin-before-runtime and rejected
  binding/computer-selection checks passed again (two tests, 17.645 seconds).
  Repository policy passed (one test, 10.678 seconds), as did changed-file
  Ruff and whitespace checks. The inventory discovers 8,185 tests in 860 modules.
  At that checkpoint HTTP/CLI/Shell wiring, full profile readiness, and
  conversation dispatch remained pending.
- The separate function-tool options and profile HTTP route family is now
  composed with the mounted host and the same transport-neutral commands.
  Requests accept the exact snapshot plus ordered opaque binding IDs, reject
  duplicate JSON keys, enforce a 16 KiB request ceiling, and check local
  authority before parsing. Reads reject request bodies; all routes reject
  unsupported query fields, and mutations reject unsupported idempotency keys.
  Replies expose only saved public labels and effect/egress summaries, keep
  detailed binding evidence private to Core, and apply `no-store` on success,
  rejection, unsupported methods, and unexpected failures. Legacy routes cannot
  expose, mutate, or default the new family. Closing the host catalog invalidates
  selection while saved intent remains readable. The surface reports Run
  availability as unavailable until full production host admission is composed.
- HTTP R&D evidence: the real catalog/create/replace/delete scenario plus five
  guard tests passed (six tests, 10.062 seconds); three further real-runtime
  revision, legacy isolation, and closure scenarios passed (27.425 seconds).
  The final real-interface lifecycle was rerun successfully after response-schema
  refinement. Actual server composition and retryable shutdown, together with
  the existing fail-closed shutdown scenarios, pass (12 tests, 0.102 seconds).
  Repository and HTTP architecture checks pass (seven tests, 13.540 seconds).
  The broad route check first exposed 18 pre-existing unlisted browser-binding
  and maintenance method registrations; their unchanged implementations are now
  explicitly inventoried along with the three new profile mutations. Its exact
  total is 174 route/method pairs (168 before this slice). Server composition
  shrank from 1,016 to 1,013 lines, and its exception ceiling was narrowed to
  match. The inventory discovers 8,196 tests in 861 modules; discovery is not
  release qualification. Changed-file Ruff, formatting, and whitespace pass.
- Standalone `agent-runs function-tool-presets list|show|delete` now uses the
  same transport-neutral profile service, without mounting providers. Saved
  intent is emitted as quoted JSON with the same public tool labels and
  effect/egress summaries; detailed schemas and invocation coordinates are
  omitted. Deletion preserves revision and nonterminal-turn fences and records
  the `local.cli` command origin and operator. Malformed arguments receive
  the existing sanitized parse error. ADR-163 keeps create/complete-replace
  on the mounted host, and the new family cannot become the legacy default.
- CLI R&D checks pass: five new read/delete, pagination/isolation, revision,
  parser, and terminal-label scenarios (8.687 seconds); two existing legacy
  preset CLI tests (8.635 seconds); and four repository/CLI-permission
  architecture checks (11.009 seconds). Changed-file Ruff, formatting, and
  whitespace pass. The inventory discovers 8,201 tests in 862 modules.
  These checks use disposable databases, without model calls or credential
  access. Shell profile controls and full Run admission remain pending.
- Each new function-tool preset now explicitly saves its text or contextual
  execution profile. The host derives the corresponding model contract for
  catalog issuance and selection resolution, including an empty tool set.
  Complete-replace can change modes only with a fresh matching snapshot and
  the existing revision/nonterminal fence. The canonical event already carries
  this field; migration 0046 adds its projection and preserves pre-0046 text
  events, bindings, stable computer selections, and legacy defaults. Reopening
  and event rebuild preserve the exact selected mode. This implements the
  dated ADR-159 clarification without changing either model/Agent package or
  the old preset families.
- Contextual selection R&D checks pass: 26 profile-store, migration, and HTTP
  guard tests (34.094 seconds); 19 contract/ADR/repository/schema checks (20.011
  seconds). The 16 service/HTTP/CLI scenarios passed except for one stale test
  query missing the now-required mode; that fixture was corrected and its exact
  scenario plus the legacy v5 store regression passed (two tests, 17.733 seconds).
  The initial real contextual save/replace and event rebuild scenarios also
  passed; a negative store-read test initially expected the wrong exception
  class and passed after matching the existing adapter contract. Changed-file
  Ruff, formatting, and whitespace pass. Discovery now finds 8,206 tests in
  862 modules; no installed home or live provider was used.
- Saved tool-model preparation now joins the exact mounted and freshly inspected
  provider artifact, package sidecar, per-model compatibility, authority
  descriptor, and current model-options observation. It derives the additive
  model-tools scope over the complete saved set and a primary-only provider
  binding context, while retaining the actual mounted handler. Composite and
  delegated providers, conflicting sidecars or authorities, model/mode/options
  substitution, unavailability, source drift, and a different mount reject.
  This is non-authorizing preparation; current Profile revision, outer worker,
  Run/Move, leaf, and context-egress admission remain separate obligations.
- Existing model-invocation events now admit the two exact tool request/response
  and authority-scope tuples without adding payload fields or content. Legacy
  request/response pairs remain exact; cross-mode or legacy scopes cannot be
  recorded as new tool-aware calls. The event adapter keeps payload, tool
  definitions, exchanges, and response material out of persisted facts.
- Model preparation R&D checks pass: five real mounted-profile scenarios
  (45.278 seconds), 17 model metadata and event-adapter cases (8.259 seconds),
  and 48 model/capability/HTTP architecture and worker-custody IPC checks (6.170
  seconds). The broader checks exposed stale model-signature expectations, a
  local worker variable colliding with a forbidden term, and ordinary dictionary
  reads misclassified as HTTP routes. These are corrected; dynamic, unbound,
  and nonliteral route registrations remain rejected and the exact route
  inventory is unchanged. A pre-existing HTTP import of browser-binding app
  internals was also removed: transport error formatting now belongs to the
  surface and its eight wire errors remain exact against the application
  protocol. The seven browser HTTP cases, import boundary, and repository policy
  pass together (nine tests, 11.081 seconds). Changed-file Ruff, formatting,
  and whitespace pass. Discovery finds 8,214 tests in 863 modules. No real model
  call, credential access, or qualification occurred.
- The private tool-aware model effect now executes the exact prepared mounted
  handler through the existing capability membrane, with fresh model and actual
  result-source grants before materialization and dispatch. It joins the exact
  Job, Run, worker generation, binding, custody owner, provider artifact, and
  explicit text/contextual contract. The contextual path requires accepted
  private artifact blocks; the outer session must still prove their custody and
  egress. Shared durable model facts admit the additive profiles without opening
  legacy dispatch or the old model callback. Definitions, inputs, outputs,
  arguments, artifact bytes, and tool exchanges do not enter these facts.
- Tool-aware model Moves use the canonical Run prefix, including intervening
  settled tool Moves. Intent commits and strict readback precede a provider
  effect; terminal model metadata, the safe capability trace, causal relation,
  and Move transition commit before private response release. Lost intent or
  settlement acknowledgement, an uncertain provider return, or worker delivery
  loss prevents response release and replay. A source grant revoked after tool
  success blocks disclosure to a still-authorized model. Review additionally
  found and fixed handler substitution under identical metadata and a copied
  tool Move borrowing another Move's valid settlement. The latter reproduced
  against the first implementation and passed after checking exact Move/Run/Job
  identity against the canonical invocation record.
- Model execution R&D checks cover 18 scenarios across the two new modules.
  The initial complete run of `python -B -m unittest
  tests.integration.agents.function_tools.test_model_moves
  tests.integration.agents.function_tools.test_model_move_limits` passed its
  then-current 16 cases (146.668 seconds). After review, the limits module plus
  `FunctionToolModelMoveTests.test_actual_tool_move_and_private_result_feed_the_next_exact_model`
  passed five cases (45.197 seconds). Final affected-source checks of the real
  round trip, mixed response rejection, uncertain membrane return, original
  mounted catalog scenario, and retained dispatch passed six cases (36.549
  seconds). The new copied-Move regression and the real round trip passed
  together (two cases, 18.840 seconds). The exact new/legacy model metadata
  contract module passed 16 cases (0.010 seconds). All commands used the
  worktree's `.venv/bin/python`; per-run outputs are retained in disposable
  `/private/tmp/branespace-mcp-model-moves-*.log` files.
- The final bound-model, model-fact, accepted-ADR, and repository architecture
  modules passed 23 checks (11.200 seconds). The broader 49-check run had two
  baseline failures: the existing application-service layout inventory omits
  older packages, and its DTO import guard rejects unchanged runtime descriptor
  imports. Both reproduce from immutable checkpoint `52157a92`; this slice does
  not relax that policy or inventory unrelated packages. The existing retained
  dispatch assertion was corrected from six to seven already-recorded-only
  profiles; the live and retained profile sets are unchanged. The final test
  inventory discovers 8,233 tests in 865 modules, without executing the full
  suite. Changed-file Ruff, formatting, whitespace, and structural policy pass.
  These checks used real staged/activated/mounted deterministic fixture
  providers and disposable databases, with no live model or credential access.
- Function-tool Agent preparation now joins the saved Agent and prepared model
  to the exact mounted v2 worker facet, independently inspected source and
  staged artifact, Agent package sidecar, and static model consumer declaration.
  Every claimed function-tool Agent package must accept its corresponding exact
  model package; preparation and Run admission share this rule. It retains the
  actual mounted launch recipe, rejects missing/conflicting facets and ordinary
  Agent handlers, and invalidates on source/artifact, handler-entrypoint, or
  mounted-owner drift. It acquires no authority and does not start a worker.
  A separately requested disposable low-level child launch proves that the
  prepared v2 recipe reaches ready and closes with clean termination evidence,
  without semantic start or provider effects.
- Agent preparation R&D passed `python -B -m unittest
  tests.integration.agents.function_tools.test_agent_preparation` (eight cases,
  65.227 seconds) and the complete `test_run_admission` module (ten cases, 86.161
  seconds). The first focused run found two fixture errors, an empty artifact
  and omitted manifest entrypoint; both were corrected before the complete run.
  Repository policy, accepted tool ADR checks, and the actual model/tool/model
  scenario passed together (13 cases, 20.137 seconds). Changed-file Ruff,
  formatting, and whitespace checks pass. Test discovery finds 8,241 cases in
  866 modules; no exhaustive suite, installed home, live model, API credential,
  or release qualification was used. The production session, profile revision,
  retained-role, leaf-scope, and context-egress joins remain pending.
- The actual session-initialization transaction now accepts the two exact
  function-tool binding profiles in the existing Job, authority, and Run
  delegation records. The first real-interface scenario exposed the closed SQL
  delegation profile constraint; migration 0047 adds only those two identities.
  It preserves dependent challenges, Move prefixes, operations, approvals, and
  physical reservations. A populated rollback/retry/reopen test preserves every
  old row and every other schema object, including triggers. The shared live
  and recorded profile sets, conversation admission, and legacy bytes remain
  unchanged. Model and tool parent checks now require the canonical
  `agent.run.v1` Job type used by session initialization.
- Both profiles derive the exact v3 context-egress scope from their v2 binding,
  model-tools scope, saved tool-set root, and host-fixed history/artifact
  selection contracts. Admission requires that scope independently of the
  model-tools, Agent-use, and leaf grants. Revocation blocks first-model
  disclosure, later disclosure after a successful tool, and dispatch after
  private materialization. No grant is created by preparation or initialization.
- Session authority R&D passed `python -B -m unittest
  tests.integration.agents.function_tools.test_session_authority` (four cases,
  37.990 seconds), including actual session initialization, model/tool/model,
  reopen, and the exact completed three-Move delegation prefix. Consent and
  retained-role currentness remain explicit fixture seams; this is not public
  conversation admission. The complete admission and local-execution modules
  passed 21 cases (182.225 seconds). Migration 0047, populated upgrade from 0008,
  blank schema, exact 0046 preservation, and old session initialization passed
  five checks together (42.801 seconds). Initial test-only revocation and
  immutability-trigger errors were corrected and the exact cases rerun; failure
  logs remain under `/private/tmp/branespace-mcp-session-authority-*.log`.
  Repository policy, accepted tool ADRs, and the v2 worker contract passed 20
  checks (10.924 seconds). Changed-file Ruff, formatting, and whitespace pass.
  Test discovery finds 8,248 cases in 868 modules without executing the full
  suite. No installed database, live provider, credential, or release evidence
  was touched.
- The Memory-disabled Profile preparation now reads one exact active saved
  revision and joins the actual mounted Agent, model, worker settings, stable
  computer selection, local typed projections, and optional native image/Web
  roles. Source/artifact and fresh-registration checks reject drift; prepared
  values remain tied to their original host generation and thread. An explicit
  bound-Memory selection is unavailable in this lane, never silently disabled.
  With an independently prepared live computer policy, it builds exact v2
  binding facts and preserves the selected text/contextual model contract even
  for an explicitly empty tool set. It creates no Run, authority, challenge,
  worker, or leaf scope. A separate fixture-consent scenario joins those actual
  binding facts to the existing canonical session transaction.
- Profile preparation R&D passed `python -B -m unittest
  tests.integration.agents.function_tools.preparation.test_profile_preparation`
  (ten cases, 104.512 seconds), before the final test-package move. Focused
  currentness and native-role scenarios passed three cases (32.641 seconds);
  actual canonical initialization, empty contextual tools, and the existing
  model/tool/model regression passed three cases (30.484 seconds). Initial
  failures exposed fixture metadata omissions and an incorrect requirement to
  activate inert retained-role steward packages; the corrected checks validate
  their exact declared packages and the selected providers' source/artifacts.
  Failure and final logs remain in disposable
  `/private/tmp/branespace-mcp-profile-preparation-*.log` files.
  The three preparation test modules now live in the sibling
  `tests.integration.agents.function_tool_preparation` package to preserve the
  existing leaf/hub and 16-child limits; no architecture ceiling was raised.
  The final repository policy plus the moved actual-binding scenario passed
  together (two checks, 21.181 seconds) under its new module path.
  Final discovery finds 8,258 cases in 869 modules without running a complete
  suite. Changed-file Ruff, formatting, and whitespace checks pass. No live
  provider, credential, installed home, or release qualification was used.
- Next within Phase 1: finish the full outer worker/source/artifact/options
  currentness boundary, eligible pre-Run capability-specific leaf-scope
  preparation, the broader provider execution lanes, and Run-delegated
  allowance consumption. The admission service requires an outer host
  currentness closure; its deterministic fixed-collection scope fixture is not
  a production generic typed-scope resolver. It currently admits only the
  secretless local lane. Actual mounted model and local tool execution now form
  one private model/tool/model round trip; the spawned worker fixture separately
  proves proposal, host custody, observation, and subsequent model disclosure.
  Joining both through a production v2 host session with all retained roles and
  conversation context materialization remains pending.
  Full conversation dispatch and readiness, production MCP source/client and
  catalog/Run joins, OAuth lifecycle,
  Shell profile controls, and the remaining HTTP/CLI authority/inspection flows
  remain unimplemented. Existing installed profiles and homes are unchanged.
- The dedicated repo-local `provider.mcp` gateway now owns the concrete
  Streamable HTTP codec and transport for two capability-specific providers.
  They explicitly target MCP 2026-07-28, with per-request version/client
  metadata, JSON and bounded request-scoped SSE, and no initialization, session,
  callback, alternate-version or replay request. The current official wire
  specification was checked before implementation. Protocol behavior remains
  wholly in this plugin; Core owns the existing closed capability packages,
  exact canonical definition/result builders, and endpoint-projection value.
- One staged gateway runtime completed two catalog pages followed by one exact
  tool call through the retained runtime handler boundary. Catalogs are complete
  and bounded, schemas stay within the existing strict dialect, annotations and
  icons are inert, and only text/canonical structured results can cross the
  response. Marker-before-bearer ordering and one raw-response admission across
  all catalog pages are exercised with synthetic contexts. Correlated remote
  errors carry evidence only; post-marker transport/parser/admission failures
  remain uncertain and trigger no retry, callback, redirect, or resource fetch.
- Production transport checks fixed public HTTPS, every observed A/AAAA answer,
  unchanged address sets, one numeric-address connection, normal certificate
  and hostname verification, bounded HTTP framing and shared traffic/deadline
  budgets. A bounded DNS slot stays occupied after a timeout until the resolver
  actually returns; no cancellation guarantee is claimed. The fault server is
  accessible only through explicit test seams, never a production loopback or
  proxy setting. This is trusted gateway code, not process containment.
- Gateway R&D passed `python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_gateway
  tests.integration.extensions.mcp_gateway.test_transport` (17 cases, 17.827
  seconds). These include a real disposable TLS handshake and wrong-hostname
  rejection, byte-fragmented SSE, DNS changes/private ranges, marker failure,
  credential-admission refusal, pagination/schema faults, timeout/disconnect,
  and no replay after dispatch. A separate focused contract run covering
  `test_mcp_contracts`, `test_arguments`, `test_model_exchange`,
  `test_binding_authority`, `test_policy_and_projections`,
  `test_invocation_records`, and accepted-tool ADR checks passed 80 cases (0.627
  seconds). The shared tool-value guard now enforces the already-frozen
  256-item array maximum before JSON decoding and direct-value snapshot traversal.
  Initial staging/registration test failures and corrected final runs are kept
  in disposable `/private/tmp/branespace-mcp-gateway-*.log` files. The sandbox
  blocked the local listener; approved reruns used only localhost and synthetic
  credentials. No external server or live account was contacted.
- This gateway checkpoint is an independently tested R&D transport slice.
  Production remote-client/source selection, sealed connection context,
  grant/dispatch persistence, tighter host deadline joins, credential reflection
  guard and final normalized-response admission, catalog publication/currentness,
  and Run integration remain required. The OAuth accessor was tested solely as
  a fixture membrane; it does not implement OAuth authorization or vault custody.
  Conversation readiness remains unavailable until those joins are complete.
  Final repository policy plus the scoped-address and SSE-line-budget regression
  cases passed three checks (19.254 seconds). Changed-file Ruff, formatting and
  whitespace pass. Discovery finds 8,278 cases in 871 modules; the complete suite
  was not executed. No release qualification, repin, or installed-home change
  was performed.

- ADR-159's 2026-09-07 clarification fixes the existing dispatch acknowledgement
  to the host's exact signed-64-bit monotonic-nanosecond cutoff. The gateway now
  tightens an integer deadline before credential access or socket establishment
  and retains it across every catalog page. Missing, malformed, expired, late,
  or excessive cutoffs permit no request or credential release and make no
  claim that the durable marker remained unconsumed. No new context method,
  package bytes, durable field, authority, or ADR-160 custody rule changed.
- The targeted deadline scenarios and accepted-tool ADR checks passed 15 cases
  (17.488 seconds). Both complete gateway modules then passed 20 cases (17.672
  seconds), including real HTTP/TLS, the earlier fault matrix, all authentication
  classes, and a host cutoff shorter than the gateway's default for both a call
  and multi-page discovery. These use the same explicitly synthetic contexts;
  production context creation and durable marker readback remain pending.
  Logs are disposable `/private/tmp/branespace-mcp-deadline-*.log` files. Final
  test discovery finds 8,282 cases in 871 modules without executing a complete
  suite. No installed home, live credential, external service, or release
  qualification was used. Final repository and accepted-tool ADR checks passed
  13 cases (10.750 seconds); changed-file Ruff, formatting, and whitespace pass.

- Remote source/client registration now publishes closed inert records through
  the existing function-tool contribution. The gateway's explicit client joins
  its two actual providers, handlers, package sidecars, release coordinates,
  and separately derived policy digests. The separate `integration.mcp` source
  plugin owns two exact public/static-Bearer connection declarations; neither
  plugin imports the other or selects a client. Source publication requires
  the same owner's declaration digest, required bounded endpoint field and
  exact secret shape. OAuth selectors without independent profile/declaration
  evidence remain unavailable. No operation context or authority is created.
- The first disposable activation rehearsal withheld both plugins because the
  new validators expected tuples instead of Core's frozen JSON arrays; the
  corrected rehearsal publishes two owner facets and one gateway client with
  DNS prohibited. Focused contract/registration checks passed 11 cases (8.416
  seconds), followed by 21 contract, existing contribution and ADR checks
  (9.273 seconds). A repository check caught two unnecessary modules exceeding
  existing package budgets; both were folded into the existing facet modules
  without changing a ceiling. After consolidation, the exact command
  `.venv/bin/python -B -m unittest tests.contract.tools.test_remote_facets
  tests.integration.extensions.mcp_gateway.test_registration
  tests.integration.extensions.mcp_gateway.test_gateway
  tests.integration.extensions.mcp_gateway.test_transport
  tests.integration.extensions.runtime_core.test_function_tool_contributions
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy -v`
  passed 50 checks (46.574 seconds), including actual HTTP/TLS fault fixtures,
  missing/duplicate/stale provider joins, source drift, and exact policy-digest
  recomputation. Logs are `/private/tmp/branespace-mcp-remote-registration-*.log`.
  Ruff, formatting and whitespace pass; discovery finds 8,294 cases in 873
  modules. Source/client options, durable custom sources and production context
  admission remain pending. The existing connection settings validator also
  needs its bounded-string keywords wired before these new declarations can
  create a usable connection. No live credential or installed home was used.

- The normal connection command now enforces string `minLength`/`maxLength`
  instead of rejecting the bounded endpoint declarations. The disposable
  real-command reproduction failed on those two unsupported keywords before
  the fix (8.466 seconds); creation/readback plus five focused string-schema
  checks then passed (8.440 seconds). Unicode character semantics, malformed
  optional/nested bounds, and continued rejection of unrelated keywords are
  covered. Invalid endpoint lengths append no connection.
- Separate normalized source and client bindings now commit exact release,
  declaration and endpoint-field metadata. The R&D `RemoteToolClientOptionsCatalog`
  joins an explicit source and connection to both actual gateway roles and
  their fixed steward packages. Its complete catalog is bounded to 256 choices,
  16 snapshots and 60 seconds; selecting requires the exact snapshot's option
  id, source and connection. The selection carries no handler, grant or secret.
  Public options contain neither endpoint nor secret references. Zero, one or
  multiple choices never supply a default. Selection and listing perform no
  network or durable operation.
- Remote connection currentness also seals the latest canonical lifecycle
  event sequence and requires its active projection to match that event's
  complete snapshot. A later same-content event stales the option even when
  its timestamp agrees. This adds no field to ADR-074's existing connection
  digest protocol. A malformed runtime containing duplicate activation
  evidence is now unavailable instead of silently deduplicated.
- The first eight option checks found a fixture targeting editable source
  instead of the activated runtime artifact. The corrected ten-case run passed
  (10.443 seconds), proving unactivated edits cannot replace the selected
  snapshot while corruption of the activated snapshot blocks selection. The
  capacity case accepts all 256 clients and rejects 257 without publishing a
  prefix. After the duplicate-activation correction, `.venv/bin/python -B -m
  unittest tests.contract.tools.test_remote_facets
  tests.integration.extensions.mcp_gateway.test_client_options
  tests.integration.extensions.mcp_gateway.test_registration
  tests.architecture.capabilities.test_accepted_agent_tools_adrs` plus the five
  focused string-schema cases in `ConnectionCommandTests` passed 45 checks
  (20.077 seconds). The existing typed-options real-save and disabled-provider
  cases passed two checks (17.673 seconds); the repository architecture-policy
  check passed (10.986 seconds). Logs are disposable
  `/private/tmp/branespace-mcp-client-options-*.log`,
  `/private/tmp/branespace-mcp-source-bindings-first.log` and
  `/private/tmp/branespace-mcp-connection-bounds-*.log` files. Ruff, formatting
  and whitespace pass. Discovery finds 8,312 cases in 874 modules, without
  executing a complete suite. Durable custom-source creation, authorized
  catalog publication, production operation contexts and conversation readiness
  remain pending. No API key, live endpoint, installed home or release gate
  was used.


- Custom MCP sources now use the accepted host-owned source brane, complete
  canonical metadata facts, revision CAS, and one exact source-to-connection
  relation. A bounded in-place ADR-159 amendment corrects the former digest-only
  creation/replacement facts so the source can actually be reconstructed. The
  relation uses the existing event participant type to name the connection's
  unique earlier creation event; no connection identity, relation-target type,
  credential-bearing source payload, or selection authority is introduced.
- Trusted transport-neutral create/read/replace/disable/delete commands join the
  exact active declaration under the source write transaction. Migration 0048
  adds only a rebuildable source projection and its canonical-lineage index.
  Creation and relation replacement are atomic, including when a caller catches
  a failed adapter write inside its transaction. Same-content replacement
  advances the revision. Disable has no re-enable path; deletion is terminal
  and source identities cannot be reused. Rebuild validates all event
  predecessors and connection identities before replacing source, brane,
  relation and adjacency projections; it neither revives a source nor performs
  credential or network access.
- The explicit gateway-client catalog now accepts either a plugin facet or a
  current custom-source brane. Custom content/revision/relation changes, inactive
  sources, connection changes, corrupted projections, and absent or ambiguous
  connection lineage withhold or stale the entire selection. Remote catalog,
  invocation and custom-source pure values now form one private
  `kernel/domain/remote_tools` leaf package. Existing plugin API leaf identities
  and wire package bytes remain exact; no package ceiling was raised.
- The first disposable real-interface scenario passed create, reopened readback,
  explicit gateway selection and disable with DNS prohibited. The initial
  custom-source regression module plus pure contract tests passed 16 cases
  (9.723 seconds). After reviewing the final layout, the custom-source tests
  plus existing binding-authority and policy/projection contracts passed 38
  cases (9.723 seconds), including a later-than-source connection creation
  rejection. Two actual staged gateway regressions passed (8.486 seconds) on
  disposable localhost servers with synthetic bearer fixtures. These are not
  production OAuth credential tests.
- `.venv/bin/python -B -m unittest
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.contract.tools.test_remote_facets tests.contract.tools.test_mcp_contracts
  tests.integration.extensions.mcp_gateway.test_client_options
  tests.integration.extensions.mcp_gateway.test_registration
  tests.integration.connections.test_connections_sqlite -v` passed 61 checks
  (71.735 seconds). The repository architecture-policy check passed
  (10.909 seconds). The final write-transaction placement was rechecked with
  `tests.contract.tools.test_custom_sources` and
  `tests.integration.extensions.mcp_gateway.test_custom_sources`; all 16 passed.
  Logs are `/private/tmp/branespace-mcp-custom-sources-*.log`. Ruff, formatting,
  and whitespace pass. Discovery finds 8,329 cases in 876 modules without
  running an exhaustive suite. Authorized catalog publication, production
  remote contexts, OAuth custody, and conversation/surface integration remain
  pending. No API key or installed home was accessed.


- The host-owned finite credential-response policy now checks the exact private
  bytes and standard/URL-safe base64 (padded/unpadded) plus lowercase/uppercase
  hex against the original response and three independent one-pass decoded
  candidates: JSON byte escapes, percent byte escapes, and numeric HTML Unicode
  entities. Bounds precede decoding; leading zeros do not create unbounded
  integers; invalid scalar entities reject. No recursive/composed decoding,
  normalization, secret hash, matched material, or disclosure handle is returned.
  This protocol-neutral policy belongs to Core because a returning provider
  cannot establish its own response-release eligibility. It does not grant
  release or replace recipient trust, operation currentness, or durable fencing.
- ADR-160's bounded clarification and exact companion fix byte/scalar and
  malformed-input handling with eight synthetic conformance vectors. The
  independent policy cases cover every fixed wrapper and decode, Unicode and
  oversized/invalid inputs, noncomposition, a separate normalized check, and
  the inclusive 1 MiB response/8 KiB private-value ceilings. `.venv/bin/python -B
  -m unittest tests.contract.tools.test_credential_response_policy
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  -v` passed 24 checks (10.817 seconds).
- The two new `McpGatewayTests` cases
  `test_host_finite_guard_blocks_wrapped_bearers_on_actual_catalog_and_invoke_returns`
  and `test_safe_raw_gateway_response_does_not_authorize_a_reflecting_normalized_return`
  passed (8.544 seconds) against the actual staged gateway and disposable
  localhost servers. Their authority/credential contexts are still synthetic;
  one deliberately injects a bad normalization after safe wire data to verify
  the independent host check. No production context, recipient acceptance or
  invalidation claim follows from these fixtures. Logs are
  `/private/tmp/branespace-mcp-credential-policy-*.log`. Ruff, formatting and
  whitespace pass; discovery finds 8,340 cases in 877 modules. Production remote
  operation admission, raw-handle/final-digest custody and atomic recipient
  invalidation remain pending, as do the OAuth and conversation/surface work.

The source-specific catalog authority slice now uses the real activated
source-only caller, explicit mounted client options, current source/connection
commitments, and registered gateway policy/package joins. Inspection returns a
bounded host-owned requirement token; authorization accepts no caller-supplied
scope, provider, or risk. Trusted CLI/HTTP command origin is checked first.
Authorization re-derives the complete selection inside the scoped-grant write
transaction. Revoke can withdraw that inspected exact grant after source drift
or runtime stop, without needing a live provider. At most 16 requirement tokens
remain live, with a lifetime no longer than the original 60-second options
snapshot. Tokens neither survive owner close nor confer dispatch authority.

The new opt-in scoped-grant read compares the current projection to its latest
canonical permission fact in one SQLite snapshot and returns that event's
sequence. It rejects a projection-only grant, stale active projection, missing
projection, wrong canonical source or closed payload. Existing generic grant
reads remain unchanged. Catalog authorization and revocation use the existing
kernel scoped permission service and acknowledged canonical readback; no new
permission store, port, migration, runtime exception or ordinary invoker path
was added. Bearer-source grants remain unavailable until their actual recipient
acceptance joins are implemented. No credential is resolved by this service.

ADR-159's bounded clarification fixes the previously unspecified endpoint
commitment as H of the exact closed `connection.endpoint.v1` record, separately
from the declaration/field projection digest and strict network admission.
Grant derivation never normalizes or retargets that value. The register, exact
companion, endpoint projection property and structural vector changed together.
No decision identity was created or retired.

Focused catalog-authority evidence (2026-09-07):

- `.venv/bin/python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_catalog_authority
  tests.integration.governance.permissions.test_scoped_permission_grants_sqlite
  tests.integration.governance.permissions.test_scoped_permission_grant_service
  tests.architecture.capabilities.test_accepted_agent_tools_adrs -v` passed
  44 checks (55.627 seconds), including 12 new catalog-authority scenarios.
- `.venv/bin/python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_client_options
  tests.integration.extensions.mcp_gateway.test_custom_sources
  tests.contract.tools.test_remote_facets -v` passed 28 checks (21.086 seconds).
- `.venv/bin/python -B -m unittest
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  -v` passed (11.136 seconds). An initial inventory-edit script missed tuple
  trailing commas; its resulting stale count failed this check, was corrected,
  and the same check passed. No product failure was hidden by this correction.
- Logs are `/private/tmp/branespace-mcp-catalog-authority-*.log`; Ruff,
  formatting and whitespace checks pass. Discovery finds 8,353 cases in 878
  modules; inventory discovery did not execute the full suite.

This is a host-service checkpoint. Discovery's production operation context,
canonical dispatch/observation lifecycle, persisted client-selection experience,
stale-grant inventory after token expiry, bearer custody, OAuth, and the
conversation/CLI/HTTP/Shell workflow remain pending. Granting invokes no
provider and performs no DNS or secret access.

The catalog operation journal now reserves an event-backed brane, commits one
dispatch transition, and records either complete observation metadata or a
content-free rejection. Its closed record includes the exact catalog authority,
canonical grant and connection revisions, request commitment, deadline, nonce,
and conditional credential-fence metadata. The pure record and replay types
create no usable fence or context. Its four-part causal relation targets the
operation, earlier connection/grant facts, and reservation event. SQLite reads
replay at most three indexed facts and validate the brane, exact participants
and all twelve adjacency entries; migration 0049 adds only that lineage index.
Mutation and readback use the owner's transaction plus a rollback savepoint.
Rebuild restores only projections and never retries or settles an interrupted
prefix. Connection edits, revoke/regrant cycles and custom-source currentness
are checked before reservation/dispatch/observation; source-facet/runtime and
credential custody checks still belong to the forthcoming host context issuer.

ADR-159's bounded in-place amendment supplies the reservation/dispatch facts
previously missing from its frozen table despite the accepted durable-marker
rule. The register, exact companion and structural checks were updated together.
Catalog descriptions remain transient admitted custody; only observation
metadata is canonical. Restart or custody loss requires explicit discovery.
A rejected catalog preserves whether dispatch started and never asserts that
no request was sent. No new ADR identity or public package shape was added.

Real-interface inspection also exposed a gateway mismatch: its focused fixtures
passed plain payloads, while ordinary host dispatch supplies an invocation
envelope. The new localhost reproduction failed before the correction. Both
registered MCP handlers now validate the envelope's payload through their
unchanged frozen request types; direct payload validation remains usable by the
existing contract fixtures. No connection authority comes from that envelope.

Focused journal/envelope evidence (2026-09-07):

- `.venv/bin/python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_gateway -v` passed all 14
  localhost gateway cases (9.367 seconds), including catalog and invoke through
  actual host envelopes. Their connection contexts remain synthetic. The failed
  reproduction is `/private/tmp/branespace-mcp-gateway-envelope-reproduction.log`;
  the passing regression is the adjacent `-regression.log`.
- `.venv/bin/python -B -m unittest
  tests.contract.tools.test_catalog_operations
  tests.integration.extensions.mcp_gateway.test_catalog_operations
  tests.integration.extensions.mcp_gateway.test_catalog_authority
  tests.architecture.capabilities.test_accepted_agent_tools_adrs -v` passed 45
  checks (24.178 seconds). The initial pure tests found two malformed-input
  diagnostic inconsistencies; both were corrected and the exact cases rerun.
- `.venv/bin/python -B -m unittest
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  tests.contract.tools.test_mcp_contracts
  tests.integration.extensions.mcp_gateway.test_catalog_operations -v` passed
  24 checks (21.994 seconds), including the final immutable-state change,
  competing SQLite connections, projection rebuild and indexed query plan.
- The final pure immutable-state checks passed six cases (0.203 seconds).
  Journal logs are `/private/tmp/branespace-mcp-catalog-operations-*.log`.
  Ruff/format/whitespace pass. Inventory discovery finds 8,371 cases in 880
  modules and executes no product tests.

This checkpoint still does not issue the production remote connection context
or run Discover from CLI/HTTP/Shell. The journal is not a credential lease,
private operation seal, raw-response handle, catalog cache, or result-release
grant. Those host joins and the broader pending workflow above remain required.

No external provider invocation, complete product suite, canonical qualification,
plugin repin, or release build was performed. These checks are R&D evidence only.

The unauthenticated production catalog coordinator now joins explicit source/
client selection, the active source-only caller, exact registered policy and
route, the canonical grant and connection revisions, and host destination
admission before invoking the staged gateway. Its private five-method context
is one-call, thread-affine, noncopyable and unpersisted. The dispatch callback
rechecks authority and the complete DNS set, commits and reads back the exact
journal transition, then acknowledges the original or tighter monotonic cutoff.
Neither an expired options selector nor journal replay can mint another context.
Static/OAuth accessors remain unavailable in this unauthenticated lane.

Complete response validation and acknowledged observation precede catalog
custody. The owner holds at most sixteen observations for at most 300 seconds;
restart, close, expiry, source/client drift or a later conflicting canonical
observation makes old custody unusable. The history check spans host owners and
never revives an older observation if the catalog changes back. It distinguishes
different connections and performs no discovery request. Missing or lost marker/
observation acknowledgement releases no content; fresh journal inspection
preserves possibly dispatched or unknown evidence without replaying transport.

Both host and gateway now independently reject unsupported noncanonical endpoint
syntax before DNS. Neither rewrites an already granted endpoint. Each pins and
rechecks its own complete public A/AAAA set; the closed context does not claim
that their separate resolver observations are shared. Timed-out host DNS jobs
retain one of four resolver slots until the OS call returns. These cooperative
plugin checks do not claim forcible cancellation or process containment.

Focused production-discovery evidence (2026-09-07):

- `.venv/bin/python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_catalog_discovery
  tests.integration.extensions.mcp_gateway.test_catalog_operations
  tests.unit.connections.test_remote_network_policy
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  -v` passed 50 checks (43.377 seconds).
- `.venv/bin/python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_transport
  tests.integration.extensions.mcp_gateway.test_gateway
  tests.integration.extensions.mcp_gateway.test_catalog_discovery.CatalogDiscoveryTests.test_real_discover_journals_before_bytes_and_publishes_complete_catalog_after_commit
  -v` passed 24 checks (27.104 seconds) after the final gateway URI correction.
- The preceding discovery/authority/journal/network regression passed 42 checks
  (41.948 seconds). A real two-page discovery proved the marker was committed
  before either request reached the disposable server. All transport tests use
  local fixtures and synthetic data, with no external service or model calls.
- Failed reproductions are preserved in
  `/private/tmp/branespace-mcp-catalog-discovery-drift-reproduction.log` and
  `/private/tmp/branespace-mcp-catalog-gateway-uri-reproduction.log`. The first
  history lookup used the response field name instead of the journal field;
  the resulting three admission errors were corrected and rerun. Final logs
  are the adjacent `-final.log`, `-drift-fixed.log` and `-uri-fixed.log` files.
  Ruff/format/whitespace pass. Inventory discovery finds 8,393 cases in 882
  modules without executing the complete suite.

This completes the unauthenticated host-service discovery slice, not the whole
MCP/tools plan. Saved remote tool selection, per-tool Agent invocation, static
credential custody, OAuth, persisted selection/expired-grant management, and
the conversation/CLI/HTTP/Shell composition remain required. No live home,
external API, dependent repin, release build or qualification was touched.

Admitted unauthenticated catalogs now participate in the existing host-service
Profile tool-options workflow when their operation ids are explicitly supplied.
No catalog or sole available tool is automatically selected. The same mounted
owner revalidates each observation, canonical history, source/client/connection,
and exact invocation-provider policy before producing scope-free candidates.
The saved binding records the critical/unclassified remote policy, separate
model-facing and observed definition digests, endpoint/source/client commitments,
and canonical observation event sequence. Catalog discovery creates no invoke
grant, and Profile save/reopen performs no MCP or model invocation.

ADR-159's dated clarification identifies the positive saved catalog revision as
the exact `kernel.agent_tool.catalog.observed` event sequence, distinct from the
operation's three-transition revision or a transient counter. The register,
exact companion and structural assertions are aligned; no package fields or
ADR identities were added. Source/client options moved from the aggregate tool
options module to the connection services, retaining their existing checks and
fixed diagnostics while avoiding a circular service dependency. Aggregate
snapshot currentness now commits each already-validated binding's digest,
keeping full catalogs within the snapshot's independent node budget. Selected
sets still retain all exact binding data and the existing 32-tool limit.

Focused mixed-Profile evidence (2026-09-07):

- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_remote_catalog_options -v`
  initially passed five of six scenarios (69.554 seconds). The 128-tool fixture
  exceeded the existing 4,096 raw JSON-token limit in a single response. Its
  corrected sixteen-page scenario passed with
  `tests.integration.agents.function_tools.test_remote_catalog_options.RemoteCatalogProfileOptionsTests.test_complete_128_tool_catalog_is_selectable_with_the_existing_32_tool_profile_limit`
  (12.708 seconds), selecting 32 of 128 remote candidates alongside two typed
  candidates without raising any limit. Early test setup/DTO mismatches were
  corrected before the mixed save/reopen scenario passed (11.769 seconds).
- `.venv/bin/python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_client_options
  tests.integration.extensions.mcp_gateway.test_custom_sources
  tests.integration.extensions.mcp_gateway.test_catalog_authority -v` passed
  34 checks (34.316 seconds), including the relocated source/client checks.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_tool_options
  tests.integration.agents.function_tools.test_preset_commands
  tests.integration.agents.function_tools.test_http_presets
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  -v` passed 45 checks (191.776 seconds). Existing duplicate OpenAPI operation-id
  warnings remain outside this change.
- Logs are `/private/tmp/branespace-mcp-remote-profile-*.log`. Ruff, formatting
  and whitespace checks pass. Inventory discovery finds 8,399 cases in 883
  modules; the complete suite was not executed.

The default HTTP composition still has no catalog owner or remote-id input;
the new mixed-source workflow is currently exercised through transport-neutral
services. Remote Run preparation/invocation, approval presentation, the broader
Agent v2 composition, static/OAuth custody, source management surfaces and Shell
remain pending. No installed home, external provider API, dependent pin,
canonical release evidence or release build was changed.

Saved unauthenticated MCP selections now join the read-only function-tool
Profile preparation path. The SQLite catalog store resolves an exact positive
canonical observation sequence and validates its complete journal and causal
projections before the host joins it to still-live catalog custody. A restart,
expired observation, later differing catalog, wrong home/runtime, substituted
coordinate, or replaced retained invocation callable cannot become a prepared
tool. The saved Profile remains durable; this join neither reconstructs tool
definitions from events nor performs implicit discovery.

Remote candidates are revalidated in catalog groups and matched to the entire
saved binding, allowing only its independently validated selection ordinal and
alias-bound definition commitment to differ from the original candidate. Mixed
typed/remote selections retain their exact handlers and build the existing v2
binding. Preparation creates no grant, Run, Move, approval, provider context,
model request, or remote invocation. Bound Memory and dispatch composition are
still separate work.

Focused saved-remote preparation evidence (2026-09-07):

- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tool_preparation.test_remote_preparation -v`
  first passed the real-interface mixed selection scenario (16.307 seconds),
  then passed four of five scenarios (75.789 seconds). The substitution fixture
  initially changed a remote id without recomputing its definition commitment,
  then used an incorrectly formatted synthetic connection digest; both were
  rejected while constructing the fixture, before host preparation.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tool_preparation.test_remote_preparation.RemoteFunctionToolPreparationTests.test_metadata_coordinate_substitution_and_cross_home_owner_are_rejected
  tests.integration.extensions.mcp_gateway.test_catalog_operations
  tests.integration.agents.function_tool_preparation.test_profile_preparation
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  -v` passed 39 checks and encountered the same one fixture error (136.968
  seconds). The catalog suite includes the new exact-sequence lookup and
  invalid/missing/corrupt causal-parent cases.
- After fixed, content-free preparation diagnostics, the retained-handler and
  catalog-drift cases passed again in the three-case boundary run (45.339
  seconds); its substitution case still used the old fixture digest. The
  corrected exact substitution case then passed alone (14.812 seconds).
  Thus all five new preparation scenarios and the eleven catalog journal
  cases have focused passing evidence. Logs are
  `/private/tmp/branespace-mcp-remote-preparation-*.log`.
- Ruff, formatting and whitespace checks pass. Inventory discovery finds
  8,405 cases in 884 modules; the complete suite was not executed. No external
  endpoint, saved API key, installed home, dependent pin or release evidence
  was used. These are R&D checks, not release qualification.

The unauthenticated MCP invocation owner now composes actual saved-tool
preparation, exact Run admission, operation approval, durable invocation
intent, the gateway's one-use marker and private result custody. A selected
remote tool derives the frozen MCP leaf scope from its saved coordinates;
Agent-use, leaf, model and context grants remain separate. A Run containing
remote tools requires canonical grant facts to agree with their projections.
The original typed executor now selects only the typed subset of a mixed
binding set, while preserving its existing package and no-egress restrictions.

The host binds one affine, nonserializable context to the exact gateway handler
and operation. The same immutable schema is in its accessor and correlated
request. Host destination admission and current Run/source/provider/grant
checks precede the durable marker, and its acknowledged cutoff tightens the
gateway's shared monotonic budget. Credential accessors remain closed in this
slice. Context access ends when the handler returns; successful bounded text
and structured JSON enter custody only after post-response admission and a
committed, acknowledged settlement. A later model call consumes the existing
private release path and untrusted result frames.

A provably unconsumed marker can settle a known no-effect failure and disable
that tool. A missing marker acknowledgement, correlated arbitrary remote
failure, invalid response after possible dispatch, or failed final admission
erases live custody and preserves the running unresolved prefix without a
retry. A known success whose settlement acknowledgement is lost discloses
nothing; inspection retains whatever canonical settlement actually committed.
The host adds no Job/Run terminal state or transport containment guarantee.

Focused remote-invocation evidence (2026-09-07):

- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_remote_execution -v` passed the
  first model -> gateway -> model scenario in 19.755 seconds, then all eight
  initial scenarios in 148.005 seconds. A separate reader at the disposable
  server verified the dispatch marker had committed before receiving bytes.
  Coverage includes partial remote errors, pre-marker destination/grant
  refusal, model revocation after the response, lost marker/settlement
  acknowledgements, no replay, private receipts, and actual context lifetime,
  copying, serialization and cross-thread rejection.
- The first attempt stopped at canonical grant validation (14.897 seconds):
  the inherited outer test fixture had directly seeded grant projections.
  The corrected fixture uses `ScopedPermissionGrantService`; no production
  grant check was weakened. Details are in
  `/private/tmp/branespace-mcp-remote-admission-debug.log`.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_remote_execution.RemoteFunctionToolExecutionTests.test_typed_selection_in_a_mixed_profile_keeps_its_existing_local_executor
  tests.integration.agents.function_tools.test_invocation_journal
  tests.integration.agents.function_tools.test_run_admission
  tests.integration.agents.function_tools.test_local_execution
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  -v` passed 54 checks (334.847 seconds). This includes the ninth remote-Profile
  scenario and two new journal deadline/currentness checks.
- Logs are `/private/tmp/branespace-mcp-remote-execution-*.log`. Ruff, formatting
  and whitespace checks pass. Inventory discovery finds 8,416 cases in 885
  modules; no complete suite or release qualification was run.

Outer Run consent and operation presentation in these tests remain explicit
fixture seams. Production conversation/worker callback and presenter
composition, pre-Run grant surfaces, catalog quarantine and source management,
static bearer custody, OAuth, and CLI/HTTP/Shell integration remain required.
The saved API key, live home, external endpoints, dependent pins and canonical
release evidence were not touched.

The unauthenticated remote Profile now has a host-owned pre-Run grant review.
`FunctionToolProfileAuthority` consumes actual saved Profile and computer
preparation custody and derives the exact model-tools, full-binding v3 context,
and each selected remote tool's Agent-use and MCP leaf scopes. It exposes finite
opaque requirement snapshots; command callers cannot submit a caller, risk,
capability, destination, scope, or digest. The empty contextual Profile derives
only its two distinct disclosure grants. Typed selections remain unavailable
here until their capability-specific durable scope preparers exist.

`authorize_all` checks every captured canonical grant revision and revalidates
the saved revision, current model/Agent/catalog/provider and computer binding
inside one transaction. Every required grant must read back active before the
command receipt can commit. Partial writes, missing writes, stale revisions,
expired review, and projection-only grants cannot produce a partial success.
The existing command-idempotency registry commits alongside the canonical grant
events; a duplicate acknowledges the earlier command without restoring a
subsequently revoked grant. Lost commit acknowledgement remains inspectable.
Per-requirement revocation withdraws the captured exact key with its current
canonical grant revision even after the Profile or provider becomes stale.
The review labels the shared exact-key revocation scope; enumerating all affected
saved Profiles is still a presentation follow-up, not a completed dependency view.

Focused R&D verification on 2026-09-07:

- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tool_preparation.test_remote_authority.RemoteFunctionToolAuthorityTests.test_exact_complete_grant_set_persists_without_running_tools_or_model
  -v` passed (20.109 seconds). Inspection caused no writes; authorization added
  exactly six grant events, without DNS, model inference, a new Run or tool Move.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tool_preparation.test_remote_authority -v`
  passed the then-current nine cases (179.839 seconds), covering atomic rollback,
  revision cycles, expiry, content-free readback uncertainty, replay after revoke,
  origin and ownership fences, and rejection of projection-only authority.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tool_preparation.test_remote_authority.FunctionToolProfileGrantExecutionTests
  tests.integration.agents.function_tools.test_remote_execution.RemoteFunctionToolExecutionTests.test_actual_model_gateway_and_model_share_exact_durable_moves_without_private_receipts
  tests.integration.agents.function_tools.test_remote_execution.RemoteFunctionToolExecutionTests.test_typed_selection_in_a_mixed_profile_keeps_its_existing_local_executor
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  -v` passed 22 checks (80.999 seconds). The actual model/MCP/model flow consumed
  this new grant review; its outer consent and operation presenter remain fixture seams.
- Final focused runs of
  `RemoteFunctionToolAuthorityTests.test_failed_third_grant_rolls_back_every_grant_event_and_command_reservation`,
  `.test_shared_exact_leaf_revocation_does_not_replay_an_old_authorization`,
  `FunctionToolProfileGrantExecutionTests.test_explicit_empty_contextual_profile_requires_only_its_two_exact_disclosure_grants`,
  and `.test_exact_profile_grants_are_consumed_by_model_mcp_and_model_moves` in
  that new module passed (four cases, 81.422 seconds). These include a silently
  missing write, actual shared keys across two distinct saved Profiles, and the
  explicit empty contextual selection. The module now contains twelve cases.
- Logs are `/private/tmp/branespace-mcp-profile-authority-*.log`. Inventory
  discovery finds 8,428 cases in 886 modules. The complete suite and release
  qualification were not run; live homes, saved API keys, external services,
  dependent pins, and canonical release evidence remain untouched.

This is transport-neutral grant composition, not a newly eligible public Run
path. Operation presentation, production conversation/worker callbacks, retained
Memory/native/computer/construction roles, concrete typed scope preparation,
catalog/source/client management surfaces, static bearer custody, OAuth and
CLI/HTTP/Shell integration remain required.

Operation-review preparation now has two additional prerequisites. The invocation
store can read the next available call ordinal from one coherent canonical
history without reserving a call, preparing approval, or creating a Move. It
requires the exact live Job/Run and completed source-model prefix, joins every
prior tool Move to a settled invocation, and rejects orphan Moves, repeated
proposals, stop/disable states, changed limits, and exhausted call/byte budgets.
Actual invocation admission repeats the same budget logic in its transaction,
including the new Move and nonce check.

Private Run custody now has an explicit `reject_before_move` path for a
host-proven admission refusal. It accepts only a closed no-effect observation,
keeps the validated model proposal and safe refusal in the private transcript,
disables that selection, and publishes no result material or fabricated Move.
Its caller must independently prove the absent invocation and any terminal
approval transition. This method does not infer those facts or replace a
presenter. The actual clean worker can receive this refusal and make its final
model callback through the existing v2 protocol.

Focused R&D verification on 2026-09-07:

- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_invocation_journal.ToolInvocationJournalTests.test_reservation_consumption_fence_and_known_success_are_atomic_and_content_free
  tests.integration.agents.function_tools.test_invocation_journal.ToolInvocationJournalTests.test_known_failure_can_be_followed_by_another_admitted_call
  -v` passed the initial two scenarios (17.643 seconds).
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_invocation_journal -v` passed all
  18 cases (155.732 seconds), including four new pre-approval history/budget cases.
- `.venv/bin/python -B -m unittest
  tests.unit.app.services.agent_tools.test_function_tool_custody
  tests.integration.agents.function_tools.test_worker_custody_protocol -v`
  passed 23 cases (3.511 seconds). Three new custody cases cover denial, expiry,
  presenter loss, substituted/effectful observations, and staged/closed custody;
  one new real-worker case verifies continuation after the pre-Move refusal.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tool_preparation.test_remote_authority.FunctionToolProfileGrantExecutionTests.test_exact_profile_grants_are_consumed_by_model_mcp_and_model_moves
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy
  -v` passed both actual-MCP/architecture checks (35.420 seconds).
- Logs are `/private/tmp/branespace-mcp-operation-review-prefix-*.log` and
  `/private/tmp/branespace-mcp-pre-move-observation-regression.log`. Ruff,
  formatting and whitespace checks pass. Inventory discovery finds 8,436 cases
  in 886 modules. These are focused checks, not full-suite or release qualification.

The next step is actual host-authored operation rendering and exact presenter
custody, followed by production callback/transport composition. The preceding
remaining-work list and limits on the fixture evidence still apply.

The next R&D slice implements actual operation presentation and consent for the
unauthenticated MCP lane. `FunctionToolOperationApprovals` binds one exact
admission owner, invocation journal and private proposal custody. It proves the
current Model-Move prefix and remaining budgets before preparing approval,
authors the complete bounded argument rendering, and persists/readbacks only
the existing content-free approval record. The rendering quotes every argument
as literal JSON (including controls, bidi marks and markup), names the exact
source, tool, endpoint and client, warns of unclassified external effects, and
discloses the selected destination model. Its full digest is joined to the
canonical request and authenticated decision; a digest alone is never the
presentation. Neither rendering nor raw arguments enter approval events.

The Web presenter registry now issues separate Job/page-affine child keys from
an existing live parent presenter. Explicit rotation retires only the exact
child; it neither rotates the parent nor follows a replacement parent silently.
Parent expiry, retirement or authority loss invalidates the child. Child
lifetimes are bounded by the parent and requested Run deadline and enforced with
UTC and monotonic time. The finite child registry retains consumed identities
and nonces instead of evicting them to admit a replay. Child keys cannot be
resolved as ordinary launch/browser/generic presenter authority. Key wiping is
best-effort Python memory cleanup, not an erasure or containment guarantee.

The owner accepts the existing exact Web proof, consumes its nonce before the
durable approval CAS and requires canonical commit readback. An acknowledged
denial, expiry or invalidation produces the existing no-Move failure observation
and disables that selection; a lost approval acknowledgement produces no
consent, result publication or automatic retry. Missing presenters and proven
catalog/grant loss before preparation produce no approval record or tool Move.
Prepared and approved requests cannot be prepared a second time while unused.
An approved record also remains subject to presenter invalidation before use.

Attaching this owner to the journal installs exact presenter checks around
reservation, dispatch-marker admission, currentness and effectful settlement.
These bounded journal operations serialize with presenter retirement; network
dispatch runs outside the presenter lock. The old journal fixtures remain
available without this new owner and do not demonstrate live presenter custody.
The new real-interface fixture uses actual Profile grants, Model Moves, Web
consent, MCP execution and the final Model Move. Outer Run consent and model
responses remain explicit fixture seams. No public operation-approval HTTP/CLI
flow or full production conversation coordinator is claimed yet.

Focused R&D verification on 2026-09-07:

- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_operation_presenter
  tests.integration.governance.authority.test_web_shell_presenter_registry
  tests.unit.governance.authority.test_web_shell_presenter` passed 37 cases
  (144.923 seconds), including nine new Job-presenter cases.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tool_approval.test_remote_review` passed the
  initial 12 cases (278.609 seconds). These exercise actual consent and MCP,
  no-Move denial, expiry, rotation, lost approval readback, duplicate preparation,
  thread/copy/close rejection, pre-dispatch retirement and post-response
  retirement. The latter preserves the uncertain effect and running Move.
- The exact `RemoteToolOperationReviewTests` cases
  `test_catalog_loss_before_preparation_is_a_no_move_failure_without_approval`,
  `test_leaf_revocation_invalidates_pending_review_but_preserves_model_continuation`,
  and `test_exact_rendering_and_real_web_decision_drive_three_completed_moves`
  passed together (68.826 seconds). The additional
  `test_grant_loss_before_preparation_does_not_create_approval_or_move` and
  `tests.architecture.repository.test_repository_architecture_policy` passed
  together (31.810 seconds). The module now has 15 focused cases.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_invocation_journal
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy` passed its
  18 journal and 17 ADR cases. Its inventory check initially mixed a loaded old
  count with newly added tests; the refreshed final inventory check above passes.
  The combined attempt took 167.811 seconds and its failure log is retained.
- Logs are `/private/tmp/branespace-mcp-job-presenter-*.log` and
  `/private/tmp/branespace-mcp-operation-review-*.log`. Initial fixture-only
  smoke errors (loopback sandboxing, a fixture attribute, and event serialization)
  are retained alongside the passing reruns. Ruff formatting/checks and
  whitespace checks pass. Discovery reports 8,460 cases in 887 modules.

This is focused conformance evidence, not release qualification or a full-suite
run. Credentials, OAuth, controlling-terminal proof, asynchronous transport and
production worker/conversation composition remain in the following phases. The
user's development API-key permission remains available; these scenarios used
synthetic model responses and disposable loopback servers, with no key access or
paid model requests. The existing remaining-work list continues to apply.

### R&D progress — bounded Web presenter delivery

The Job/page approval owner now has a request-thread delivery bridge. Only the
Run thread touches proposal custody, admission, and its database; authenticated
Web requests receive immutable review snapshots or queue one exact proof. Both
waits and decision acknowledgements are bounded. A timed-out or disconnected
waiter does not deny consent, cancel the Run, or retry an effect. Exact command
replays return finite process-local acknowledgement metadata; custody loss does
not claim durable command replay or recreate the review.

The bridge checks the kernel command-origin policy before selectors, binds every
request to its Job, Run, worker and live page key, and releases the presenter lock
before waiting or performing MCP I/O. Terminal delivery removes the private
argument rendering. Lost approval readback reports `outcome_unknown` without
dispatch. Explicit host shutdown immediately retires the page key and wakes the
Run, while leaving an unacknowledged prepared record inspectable. A deterministic
cross-thread shutdown scenario exposed and corrected foreign-thread mutation of
the owner's in-flight private state.

Focused evidence includes five passing scenarios: approve then execute through
the actual MCP provider, wait timeout then deny, rejected proof and exact replay,
shutdown during currentness checking, and lost approval acknowledgement. Logs are
`/private/tmp/branespace-mcp-presenter-bridge-*.log`. The earlier shutdown failure
and rejected package layouts remain recorded. Delivery now belongs to the
existing Web presenter package; no package budget or exception was increased.
The repository policy and two service import-boundary checks pass (3 tests,
12.993 seconds), recorded in
`/private/tmp/branespace-mcp-presenter-delivery-architecture.log`. Test discovery
reports 8,465 cases in 888 modules. Ruff and whitespace checks pass.
After the final file placement, the actual approval-to-MCP path and deterministic
shutdown scenario pass again (2 tests, 47.165 seconds), recorded in
`/private/tmp/branespace-mcp-presenter-delivery-real-path.log`.

This bridge is application composition, not yet an HTTP route, Shell component,
production worker coordinator, or a controlling-terminal presenter. Its
verification used synthetic browser/model data and disposable loopback MCP
servers without credentials or paid model requests. Full integration and the
remaining implementation phases below are still required; this is R&D evidence,
not release qualification.

### R&D progress — real worker through model, consent and MCP callbacks

A finite host callback adapter now joins the v2 worker frames to actual
`FunctionToolModelMoves`, Run proposal/transcript custody, the live Web presenter,
and `RemoteFunctionToolExecutor`. It independently matches wire proposal/tool
ordinals and canonical arguments to host-held identity, obtains operation consent,
and emits only the closed safe observation and result-handle ordinal. One custody
instance accepts one adapter. Model outputs become worker proposals only after
the Model Move is acknowledged and Core validates the alias and arguments.
Malformed proposals become repair observations without a Tool Move. Callback
integrity or uncertainty closes private callback custody; a content-free diagnostic
survives the worker transport's sanitized failure for later host inspection.

The closest-interface test now launches the exact staged Agent recipe from the
prepared Profile and uses the resulting real worker generation throughout
admission, model identity, approvals and the journal. The child imports the public
v2 API and executes the actual worker IPC. Its model responses, browser decisions,
outer Run consent/currentness and retained-role envelope remain explicit fixtures.
The live catalog, saved Profile, canonical grants, model/MCP capability routes,
approval HMAC and Moves are actual implementations.

Six scenarios pass (151.948 seconds): success with three acknowledged Moves;
denial followed by a rejected attempt to reuse the disabled tool and a final model
answer; malformed and invalid-argument proposal repair before one dispatch;
proven pre-dispatch failure followed by model continuation; an uncertain partial
remote effect stopping the worker while preserving a running Tool Move and live
Job/Run; and substituted IPC arguments rejected before approval or invocation.
Private result material reaches only the bound model's host-authored exchange,
and stays out of worker frames and invocation receipts. Duplicate adapter binding,
copy/pickle and foreign-thread inspection are also checked.

Verification commands were:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_remote_worker
.venv/bin/python -B -m unittest tests.unit.app.services.agent_tools.test_function_tool_custody tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The second command passes 20 tests in 14.156 seconds. Logs are
`/private/tmp/branespace-mcp-real-worker-regression.log` and
`/private/tmp/branespace-mcp-real-worker-custody-architecture.log`. Earlier smoke
failures remain under `/private/tmp/branespace-mcp-real-worker-*.log`: they exposed
a fixture import error, the adapter's list-versus-tuple constructor mismatch and
the frozen IPC generation mapping at the existing model API. The corrected
success path first passed in 27.442 seconds before the six-case regression run.
Content-free failure locations prevent a secondary browser disconnect from
hiding the original fixture failure. Discovery reports 8,471 tests in 889 modules;
Ruff and whitespace checks pass, without package-budget changes.

This slice is limited to secretless remote tools. It does not yet compose the
production outer session, retained-role callbacks, callback-delivery and
cancellation proofs, conversation publication, HTTP/Shell delivery, typed-tool
approval, credentials or OAuth. Those remain required by the complete workflow.
No live account, API key, paid model request or release-qualification gate was used.

### R&D progress — live Run currentness for function-tool callbacks

The callback admission now has a concrete Profile/session/worker currentness
owner. It joins the guarded canonical initial-session claim, exact selected
computer proof, staged worker recipe and generation, saved Profile revision,
Agent settings, active runtime sources, and current model/context grants.
Effects require the worker to be executing the exact Run and semantic session.
Unused remote catalog custody is deliberately outside model-only revalidation:
denying a tool and then losing its catalog still permits a final model answer.
Selected tools retain their own source, catalog and leaf-authority checks.

Five focused cases initially passed in 164.736 seconds: actual model/consent/MCP
continuation, rejection before worker semantic start, continuation after denied
catalog loss, pre-call grant revocation, and preservation of an uncertain tool
effect. A subsequent adversarial case reproduced a gap after model settlement:
revoking context egress still allowed a proposal frame to reach the worker.
The final delivery check now reads both canonical grants again. That regression,
normal continuation and denied-catalog continuation pass (3 tests, 105.586
seconds). Failure and correction evidence remain in
`/private/tmp/branespace-mcp-live-currentness-delivery-{repro,fix}.log`.

Verification used `python -B -m unittest` with the
`tests.integration.agents.function_tool_approval.test_live_currentness` module
for the initial five cases and the three named delivery cases above afterward.
The existing session authority round trip/reopen case passes (1 test, 9.978
seconds). The final actual worker round trip passes again (1 test, 44.114
seconds) after renaming the private model effect method to `invoke_in_move`.
The unchanged SQL boundary detector had conservatively matched its old
`execute()` spelling; no SQL, new exception or detector relaxation was added.
`tests.architecture.repository.test_repository_architecture_policy` and
`tests.architecture.repository.test_import_and_core_boundaries` pass together
(32 tests, 21.932 seconds). Logs use the
`/private/tmp/branespace-mcp-live-currentness-*.log` prefix. Discovery now reports
8,477 tests in 890 modules. Ruff and whitespace checks pass.

This remains an R&D slice with synthetic model/browser data, disposable local
MCP endpoints and fixture initial consent. It adds no durable schema, kernel
contract, release evidence or production eligibility. Full outer launch
composition, the host frame-delivery/cancellation boundary, retained roles and
the remaining end-to-end workflow are still required. No API key or paid model
request was used.

### R&D progress — actual host input custody and final IPC delivery

`FunctionToolWorkerHostSession` now binds one actual callback adapter and worker
to their exact currentness owner, Run/session affinity and original input. The
host resolves base/transient handles, retains an acknowledged completed Move
prefix for each pending frame, and checks the live model boundary again inside
the short lock held through the worker transport's bounded enqueue. Local
cancellation uses that same lock. Only host-originated invocation activity may
represent tool lifecycle; compatible Engine tool-activity frames are accepted
without publishing them as authoritative tool events.

The existing guarded callback-freeze proof now recognizes this second concrete
host, without accepting arbitrary implementers or raw affinity values. Freeze
retires host input and private tool transcript/result custody. If a transport
failure occurs after settlement but before its delivery window, the pending
frame can be discarded only after exact reaped-worker evidence is available.
Its captured prefix is then read again; a mismatch or failed read preserves
uncertainty. Neither local freeze nor this host manufactures a lifecycle
terminal state or proves that a durable cancellation command succeeded.

The first smoke exposed immutable IPC JSON being passed to existing plain-JSON
input helpers (22.753 seconds); explicit conversion after bounded validation
fixed it (1 test, 46.386 seconds). Seven focused scenarios pass in 229.135
seconds: success and private cleanup, denial and continuation, both orderings
of local revocation versus enqueue, grant revocation after the callback but
before actual enqueue, substituted original input, and uncertain remote effects.
The additional pending-frame test reproduced a freeze failure (39.976 seconds).
It now verifies that live-worker discard is refused and post-reap retirement
preserves the known settlement (1 test, 41.202 seconds).

Verification commands were:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_host_session
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_host_session.FunctionToolWorkerHostSessionTests.test_worker_loss_before_tool_frame_delivery_can_freeze_known_settlement
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_import_and_core_boundaries tests.unit.agents.runs.test_sequential_agent_worker_host_session
```

The first command ran the initial seven cases; the eighth was added afterward.
The final architecture/import/legacy-host command passes 50 tests in 23.810
seconds. Two application import checks also passed with the earlier repository
checks (34 tests, 25.550 seconds). Logs and useful failures remain under
`/private/tmp/branespace-mcp-host-session-*.log`. Inventory now contains 8,485
tests in 891 modules. Ruff and whitespace checks pass; no architecture budget
or exception changed.

This is focused R&D with actual worker IPC, disposable MCP, and synthetic model
and browser responses. Initial outer consent remains a fixture. Full outer
launch, durable cancellation/terminalization and conversation composition,
retained effect roles, proposal-rejection receipts, public surfaces, typed tools
and credentials/OAuth remain part of the required workflow. No release gate,
account credential or paid model call was used.

### R&D progress — canonical pre-Move rejection receipts

Malformed, invalid-argument and unavailable-tool proposals, plus acknowledged
pre-Move operation refusals, now write ADR-159's existing
`kernel.agent_tool.proposal.rejected` event before their worker observation is
published. The immutable receipt contains only its version/revision, Run and
completed source Model Move, proposal ordinal, optional exact binding digest
and closed diagnostic. Unknown aliases and malformed proposals invent no
binding. The shared closed-payload validator belongs with the existing kernel
tool values because both canonical writing and independent reading must enforce
the same Core-owned metadata contract; no plugin owns this authority evidence.

SQLite appends and reads these bounded events directly without a new table,
schema identity or shadow truth. The store verifies the saved Run binding,
completed source Model Move, source order, actor, unique proposal, absence of a
tool reservation, and terminal status of any operation approval. A pending
approval cannot become a refusal receipt. The invocation journal also refuses
to reserve a tool from a source Model Move already rejected. Known failures
after reservation retain their ordinary Tool Move settlement and receive no
pre-Move rejection event. Receipt readback loss closes callback custody and
stops publication without retrying or pretending that acknowledgement succeeded.

The real host repair scenario first reproduced two absent receipts (53.030
seconds). The first implementation run wrote them; one assertion incorrectly
expected `invalid_arguments_json` instead of the existing
`arguments_schema_invalid` diagnostic and was corrected. The companion older
worker repair scenario passed in that same two-case run. Worker callback
fixtures now initialize an actual canonical session claim even when their
outer-currentness policy remains a fixture.

Five actual-worker scenarios pass (224.713 seconds): proposal repair before one
tool call; denial/disabled reuse with fresh-connection readback, duplicate-history
rejection and reservation exclusion; lost acknowledgement with no refusal frame
or Tool Move; a known post-reservation failure with contradictory-receipt
rejection; and refusal to record a still-pending approval. Verification commands:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_rejection_receipts
.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_invocation_journal
.venv/bin/python -B -m unittest tests.contract.tools.test_invocation_records
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_live_currentness.FunctionToolLiveCurrentnessTests.test_catalog_custody_loss_after_denial_still_allows_model_continuation
```

The journal, contract and architecture commands pass 18, 10 and 34 tests in
160.803, 0.207 and 26.856 seconds respectively. The catalog-loss continuation
case passes in 40.214 seconds. Logs, including the original missing-receipt
failure, remain under `/private/tmp/branespace-mcp-rejection-receipts-*.log`.
Discovery contains 8,492 tests in 892 modules. Ruff, formatting and whitespace
checks pass. No source/package budget, dependency or exception was increased.

These are focused R&D results from disposable MCP and synthetic model/browser
data, not release qualification. Public receipt projection, full Run inspection
and terminalization, outer consent/launch, retained roles, typed tools and
credential/OAuth integration remain required. No account credential or paid
model request was used.

### R&D progress — proposal currentness at worker delivery

The actual host now retains a settled model response until its final callback
delivery window. Inside that window, Core validates the selected tool's exact
source/catalog and grants, the canonical completed Move prefix, next call
ordinal, and remaining sealed budgets before constructing the worker proposal.
An unavailable leaf or exhausted budget consumes the proposal as a closed
pre-Move rejection, disables only that binding, and acknowledges the existing
canonical rejection receipt before publication. Model/Root loss still prevents
delivery; an unconfirmed invocation history or rejection acknowledgement stops
without a refusal frame and preserves uncertainty.

The concrete reproduction closed catalog custody after the model callback and
observed a valid proposal at the parent IPC send boundary (26.491 seconds,
failed as expected). The corrected scenario rejects that proposal and repeated
selection while allowing the final model answer. Its first rerun and a normal
approved MCP round trip passed together (2 tests, 86.076 seconds).

The new response handle is identity-only, owner-thread-bound, one-use and
valid only in its exact host delivery window; freeze/loss makes its response
unreachable. The existing deferred computer-result mechanism has its second
concrete consumer, so the private runtime protocol and materializer share a
name. Deferred results remain limited to computer and tool-model operations.
No worker wire schema, published SDK, kernel abstraction or dependency changes.

Verification commands and results:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_proposal_delivery
.venv/bin/python -B -m unittest tests.unit.app.services.agent_tools.test_function_tool_custody
.venv/bin/python -B -m unittest tests.integration.extensions.runtime_agents.test_sequential_agent_worker_computer_protocol tests.integration.agents.function_tools.test_worker_custody_protocol
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_host_session.FunctionToolWorkerHostSessionTests.test_local_revocation_before_proposal_enqueue_blocks_delivery tests.integration.agents.function_tool_approval.test_host_session.FunctionToolWorkerHostSessionTests.test_enqueue_first_excludes_local_revocation_until_frame_is_sent tests.integration.agents.function_tool_approval.test_host_session.FunctionToolWorkerHostSessionTests.test_grant_revoked_after_callback_is_checked_at_actual_enqueue tests.integration.agents.function_tool_approval.test_rejection_receipts.FunctionToolRejectionReceiptTests.test_repaired_proposals_leave_only_metadata_receipts_before_one_tool_move tests.integration.agents.function_tool_approval.test_remote_worker.RemoteFunctionToolWorkerTests.test_denial_disables_exact_tool_and_worker_finishes_without_tool_moves
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

These pass 6, 19, 9, 5 and 34 tests in 218.219, 0.426, 8.526, 165.506 and
25.358 seconds respectively. The six delivery cases cover catalog loss, exact
leaf-grant revocation, a real exhausted one-call reservation budget, deferred
custody misuse, lost rejection acknowledgement, and unconfirmed invocation
history. The first unit run had one new test-helper typo, corrected before its
successful rerun. Logs remain under
`/private/tmp/branespace-mcp-proposal-delivery-*.log`.
Discovery contains 8,500 tests in 893 modules. Ruff, formatting and whitespace
checks pass; no package ceiling or architecture exception changed.

These disposable local MCP and synthetic model/browser scenarios are focused
R&D evidence. Full Run lifecycle/inspection, production outer consent and
launch, retained roles, typed tools, public surfaces, bearer and OAuth paths
remain required. No account credential, paid model request, exhaustive gate,
dependent repin or release artifact was used.

### R&D progress — acknowledged function-tool lifecycle snapshots

The actual Run host now implements the existing lifecycle-freezer seam. Model
Moves retain their acknowledged intent/terminal event identities and causal
relation; the tool journal retains acknowledged reservation, dispatch,
settlement and Move metadata after retiring active effect custody. Freeze
merges these records in canonical Move order and checks the durable prefix and
tool journal readback. It never replaces a lost acknowledgement with newly read
success. Snapshot creation performs no Job/Run closure and retains no arguments,
result material or model text.

The shared application snapshot role set now represents `tool_invocation`.
The old lifecycle's effect entry explicitly refuses that role; actual tool
execution remains owned by its independently admitted journal. Known tool
failure still produces a completed Move and no failed tail. Unresolved remote
effects retain a running Move with no settlement and an uncertain snapshot.
Model failures retain their existing Run-fatal failed-tail behavior.

The concrete worker reproduction first completed its MCP round trip and then
failed because the host lacked `freeze` (48.160 seconds). The same scenario
passed after implementation (51.901 seconds). Seven worker cases subsequently
passed in 277.692 seconds under the test module's original name:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_lifecycle_snapshot
.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_invocation_journal
.venv/bin/python -B -m unittest tests.integration.agents.runs.test_sequential_agent_move_lifecycle.SequentialAgentMoveLifecycleTests.test_tool_snapshot_role_cannot_enter_legacy_move_execution tests.integration.agents.runs.test_sequential_agent_move_lifecycle.SequentialAgentMoveLifecycleTests.test_known_provider_failure_forms_one_failed_tail_and_never_retries tests.integration.agents.runs.test_sequential_agent_move_lifecycle.SequentialAgentMoveLifecycleTests.test_effect_or_t2_uncertainty_is_poisoned_and_never_retried tests.integration.agents.runs.test_sequential_agent_move_lifecycle.SequentialAgentMoveLifecycleTests.test_freeze_is_idempotent_and_transient_values_are_not_durable
.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_model_moves.FunctionToolModelMoveTests.test_late_revocation_before_handler_settles_known_failure_without_provider_call tests.integration.agents.function_tools.test_model_moves.FunctionToolModelMoveTests.test_lost_intent_ack_preserves_running_prefix_without_provider_call tests.integration.agents.function_tools.test_model_moves.FunctionToolModelMoveTests.test_mixed_response_is_invalid_and_persists_no_private_provider_fields
```

The journal, legacy-lifecycle and model commands pass 18, 4 and 3 tests in
158.197, 52.782 and 30.708 seconds. The seven worker cases cover success, known
tool failure, unresolved tool effect, failed model result, lost model and tool
settlement acknowledgements, and duplicate settlement history. Architecture
checking caught the new module as a seventeenth child of `function_tools`; its
unchanged tests now live beside the shared host fixtures in
`tests.integration.agents.function_tool_approval.test_lifecycle_snapshot`.
No package budget was increased.

Final review also put live model-receipt construction inside the post-T1
uncertainty boundary. Its focused injection proves that failed capture after
commit leaves the Move running and invokes no provider. The final commands are:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_lifecycle_snapshot.FunctionToolLifecycleSnapshotTests.test_frozen_host_preserves_completed_model_tool_model_prefix tests.integration.agents.function_tools.test_model_moves.FunctionToolModelMoveTests.test_failed_live_receipt_capture_after_t1_keeps_running_move_and_no_effect tests.integration.agents.function_tools.test_model_moves.FunctionToolModelMoveTests.test_lost_terminal_ack_never_releases_or_replays_known_response
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

These pass 3 and 34 tests in 71.153 and 26.120 seconds. Failure and success logs
remain under `/private/tmp/branespace-mcp-lifecycle-snapshot-*.log`. Discovery
contains 8,509 tests in 894 modules. Ruff, formatting and whitespace checks pass.
No published schema, migration, dependency or kernel primitive was added.

These are disposable R&D checks. The function-tool terminal currentness and
aggregate fact fence, durable Run closure, cancellation integration, inspection,
outer preparation, retained roles, public surfaces and credential/OAuth work
remain required. No live credential, paid request or release gate was used.

### R&D progress — aggregate function-tool Run closure

The actual function-tool host now joins the existing sequential aggregate
terminalizer. A clean model → MCP tool → model worker run, acknowledged Move
snapshot and reaped process close the Job, Run and delegation in the existing
atomic transaction, with the existing strict terminal readback. Repeating
closure writes no second terminal trace; the existing rejection reason remains
`structural_invalid`. No Job, Run, Move or response schema changed.

Terminal currentness requires the exact closed callback owner, same transaction
connection, captured Profile/model/Agent/computer bindings and grants, canonical
Root/delegation lineage, and actual worker termination evidence. A temporary
metadata-read scope inspects the same captured runtime; it cannot reopen the
revoked callback scope. Failed observation remains distinct from proven
revocation. The concurrent durable cancellation path is still separate work.

The aggregate tool-fact checker uses bounded canonical invocation, approval and
rejection readers on the same SQLite connection. It checks exact Tool Move and
live receipt correlation, historical leaf/model/Agent context, consumed or
terminal approval inventory, unique proposals/challenges/nonces, contiguous
proposal and call order, constant Run limits, accumulated budgets, and the
stop/disable rules. Historical leaf metadata needs no renewed effect authority
or speculative catalog request. A known failed tool settlement keeps its Move
completed and permits Run completion; denied proposals create no Tool Move.
An unresolved remote effect cannot be closed as a worker failure. A failed
model response retains its ordinary fatal Move and Run failure behavior.

The initial focused reproduction failed because the terminal fence rejected
this currentness owner. Follow-up evidence includes seven passing real-host
scenarios, actual pending/foreign/orphan/duplicate fact rejection, and the lost
terminal-readback case: the committed Run is completed, but the caller receives
`outcome_unknown` without an answer or a retry that manufactures success.

Commands and results:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_terminalization
.venv/bin/python -B -m unittest tests.integration.agents.runs.test_sequential_agent_terminalization tests.integration.agents.runs.test_sequential_agent_launch_failure_terminalization
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_terminalization.FunctionToolTerminalizationTests.test_actual_model_tool_model_run_closes_once_after_clean_worker_and_frozen_callbacks tests.integration.agents.function_tool_approval.test_terminalization.FunctionToolTerminalizationTests.test_denied_proposal_and_later_disabled_proposal_complete_without_tool_move tests.integration.agents.function_tool_approval.test_terminalization.FunctionToolTerminalizationTests.test_call_then_budget_rejection_share_one_proposal_order_and_complete tests.integration.agents.function_tool_approval.test_terminalization.FunctionToolTerminalizationTests.test_lost_terminal_readback_withholds_answer_without_repeating_closure
```

These passed 7 tests in 290.021 seconds, 15 legacy tests in 108.358 seconds,
and 4 final scenarios in 180.991 seconds, respectively. The first module run
preceded the final two added tests. Architecture review caught growth in the
existing oversized role-fact module. Aggregate traversal/cardinality helpers
now live in the existing terminal-fence module; the role-fact module is below
the unchanged 1,000-line limit, and its obsolete exception was removed. AST
comparison confirms the three relocated pre-existing helper bodies are
unchanged. After relocation:

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_terminalization.FunctionToolTerminalizationTests.test_actual_model_tool_model_run_closes_once_after_clean_worker_and_frozen_callbacks tests.integration.agents.function_tool_approval.test_terminalization.FunctionToolTerminalizationTests.test_orphan_foreign_and_pending_tool_facts_cannot_enter_terminal_snapshot
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

These passed 2 and 34 tests in 103.819 and 25.160 seconds. Discovery contains
8,518 tests in 895 modules. Ruff, formatting and diff whitespace checks pass;
failure/success logs are `/private/tmp/branespace-mcp-tool-terminalization-*.log`.
These are disposable R&D checks with fixture outer consent and synthetic model
and browser responses. Run/turn receipt inspection, public outer preparation,
conversation publication, durable cancellation, retained roles, typed tools,
public surfaces, static-bearer custody and OAuth remain required. No live
credential, paid request, dependent repin or release qualification was used.

### Durable Function-Tool Receipt Reads — 2026-09-07

The private receipt service now rebuilds known settlements and pre-Move
rejections from one bounded, read-only SQLite snapshot. It validates the
canonical Job/Run creation events, immutable delegation scope, exact saved
bindings, source Model facts, approvals, invocation lineages and causal
relations. Labels come from the recorded binding; receipts contain no raw
arguments, results, credentials, endpoint URLs or provider errors. Settlement
and rejection event sequences give stable pagination. Unsettled invocations
produce no receipt, settlement timestamp or known-unsuccessful count.

The existing historical Job parser now admits only the two exact accepted
function-tool packages and binding v2, with frozen historical contract and
runtime-requirement digests. Its binding-set/model-scope joins and v2 digest
protocol remain independent of current admission. The rejection store uses
this historical parser for reads and still requires current admission for
writes. Remote leaf scope derivation is shared with live preparation without
consulting providers or renewing authority.

Focused commands:

```sh
.venv/bin/python -B -m unittest tests.contract.tools.test_worker_session_v2 tests.integration.agents.function_tool_approval.test_receipt_inspection.FunctionToolReceiptQueryTests
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_receipt_inspection.FunctionToolReceiptInspectionTests
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_receipt_inspection.FunctionToolReceiptInspectionTests.test_completed_mcp_receipt_is_rebuilt_after_host_custody_is_erased
.venv/bin/python -B -m unittest tests.integration.agents.runs.test_sequential_run_computer_operation_sqlite_integrity.SequentialRunComputerOperationSQLiteIntegrityTests.test_completed_historical_run_survives_current_contract_digest_drift tests.integration.agents.runs.test_sequential_run_computer_operation_sqlite_integrity.SequentialRunComputerOperationSQLiteIntegrityTests.test_recorded_job_parser_retains_exact_v1_through_v4_packages tests.integration.agents.runs.test_sequential_run_computer_operation_sqlite_integrity.SequentialRunComputerOperationSQLiteIntegrityTests.test_recorded_job_parser_requires_exact_computer_contract_by_platform tests.integration.agents.runs.test_sequential_run_computer_operation_sqlite_integrity.SequentialRunComputerOperationSQLiteIntegrityTests.test_recorded_job_parser_keeps_dynamic_release_pins_syntactic
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The contract/query command passed 10 tests in 0.383 seconds; the legacy and
architecture commands passed 4 and 34 tests in 35.075 and 24.708 seconds.
The five real-worker scenarios ran in 232.521 seconds: four passed, while
the restart scenario exposed fixture mistakes (duplicate events selected a
setup Job, and immutable-row triggers blocked corruption injection). After
correcting those isolated database-copy fixtures, that scenario passed in
48.848 seconds, including fresh-process readback and all seven corruption
cases. No product change was needed for those fixture failures. Earlier
reproduction and fix logs are retained under
`/private/tmp/branespace-mcp-tool-receipts-*.log`.

Discovery contains 8,525 tests in 896 modules; this is not a full-suite run.
Changed-file Ruff, formatting and diff whitespace checks pass. These remain
disposable R&D checks, without saved credentials or paid model requests.
The private receipt projection does not classify Run/turn completion or
uncertainty. The additive public Run inspector and turn receipt page, outer
preparation, conversation publication, cancellation, retained roles, typed
tools, public surfaces, bearer custody and OAuth remain required.

### Function-Tool Run And Turn Inspection — 2026-09-07

The additive Run inspector now verifies the whole canonical Move prefix in a
read-only snapshot while returning a bounded page. It joins Job/Run lifecycle,
delegation, retained role facts, tool receipts and exact conversation-turn
events and relations. Duplicate or contradictory history outside the requested
page invalidates the entire projection. Historical inspection needs no mounted
provider, current grant or private worker custody.

A canonical terminal uncertain turn plus its dispatch-fenced, unclosed tool
Move produces `outcome_unknown`, with the unresolved intent and exact Run lane.
The Job, Run and Move remain running. A dispatch without that turn proof remains
`running`; neither case creates a settlement, receipt or unsuccessful count.
Known tool failures remain completed Moves, and a completed turn retains its
canonical state with an orthogonal `completed_with_tool_limitations` flag.

The shared application readers are available through the two planned HTTP
routes and the `agent-runs function-tool-inspect` and `agent-sessions
tool-receipts` CLI commands. HTTP checks authority before identities and queries,
returns closed metadata with `Cache-Control: no-store`, and distinguishes empty
pages, missing/mismatched records, malformed queries and unavailable truth.
The original Run route, inspection schema and CLI commands retain their behavior.

The real turn scenario exposed a missing SQLite profile constraint. Migration
0050 adds exactly the two accepted function-tool turn identities, preserving
old records, attachments, indexes, presenter constraints and immutability.
The existing kernel turn record recognizes those durable identities without
adding either to legacy live admission. A plugin cannot supply this change:
the existing kernel record and SQLite projection own the turn identity check.

Focused verification:

```sh
.venv/bin/python -B -m unittest tests.unit.agents.sessions.test_session_turns tests.contract.tools.test_worker_session_v2
.venv/bin/python -B -m unittest tests.system.substrate.persistence.test_function_tool_turn_migration tests.system.substrate.persistence.test_database_migrations.DatabaseMigrationTests.test_migration_0008_home_upgrades_to_current_with_representative_data
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_run_inspection tests.integration.agents.function_tool_approval.test_turn_inspection
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_inspection_surfaces tests.integration.agents.runs.test_sequential_http_routes.SequentialHttpRouteTests.test_inspection_preserves_legacy_ids_and_enforces_exact_query_grammar tests.system.agents.runs.test_cli_agent_runs.AgentRunCliTests.test_sequential_inspection_forwards_page_and_prints_exact_contract_json tests.system.agents.runs.test_cli_agent_runs.AgentRunCliTests.test_inspection_rejects_page_bounds_before_storage
.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_http_presets.FunctionToolHttpShutdownTests.test_server_composes_one_catalog_with_the_mounted_host_and_shutdown_owner tests.integration.agents.function_tools.test_http_presets.FunctionToolHttpShutdownTests.test_catalog_close_is_retryable_and_precedes_runtime_teardown
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_import_and_core_boundaries tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

These passed 14, 2, 7, 10, 2 and 34 tests respectively, in 0.396, 17.808,
277.084, 9.723, 0.071 and 23.951 seconds. The worker checks cover actual disposable
MCP success, known no-effect failure, external uncertainty and fatal Model
failure, plus fresh-process/HTTP/CLI projection and corrupted database copies.
Migration coverage includes populated upgrade, rollback, foreign keys, exact
profile/presenter cross-products and repeat application. An early migration run
also discovered the imported fixture class (18 tests, one stale migration-count
assertion failed); discovery was corrected and the current upgrade assertion
updated from 47 to 50 migrations. Reproduction and intermediate failure evidence
remain under `/private/tmp/branespace-mcp-function-*.log`.

The architecture check initially rejected four extra composition-root lines.
Related Agent Run endpoint assembly now lives in its existing feature composition
module; the entry point is 998 lines and its former size exception was removed.
Discovery records 8,541 tests in 900 modules, not a full-suite run. Changed-file
Ruff, formatting and whitespace checks pass.

This is R&D evidence with synthetic model responses and a fixture outer-consent
seam. Ordinary Profile submission, active turn/Run provenance before effects,
conversation publication, cancellation, retained roles, typed tools, remaining
public management/approval surfaces, bearer custody and OAuth remain required.
No installed home, saved credential, paid model, dependent pin or release
qualification was used.

### Initial Function-Tool Challenge Storage — 2026-09-07

The initial-consent table also rejected the accepted function-tool profiles.
Migration 0051 adds only their exact request pairs: text conversation v2 and
contextual conversation v3. It copies the current table definition, all six
triggers and both indexes from the schema through 0050; it does not reconstruct
an older version of consumption, lifecycle or cross-resource exclusion rules.
No challenge, approval, Run or grant is created by this migration.

The focused reproduction failed for both profiles at the old SQLite constraint
(one test, two subtest errors, 8.648 seconds). After the change, the exact pairs
passed in 9.694 seconds; swapped pairs remain rejected. Final verification:

```sh
.venv/bin/python -B -m unittest tests.system.substrate.persistence.test_function_tool_turn_migration tests.system.substrate.persistence.test_database_migrations.DatabaseMigrationTests.test_migration_0008_home_upgrades_to_current_with_representative_data
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
```

These passed four tests in 39.309 seconds and one repository-policy check in
11.381 seconds. Coverage preserves existing challenges, turn attachments,
delegations, operation approvals and an active computer-resource reservation;
it also verifies complete migration rollback, unchanged unrelated schema,
foreign keys, repeat application and the 0008-to-current upgrade. Discovery is
8,543 tests in 900 modules, not a suite run. Ruff, formatting and whitespace
checks pass. Evidence is `/private/tmp/branespace-mcp-function-tool-challenge-profiles-*.log`.

This closes a persistence prerequisite for the outer approval ceremony. The
transient function-tool challenge variant, trusted presentation, currentness,
atomic consent consumption and ordinary conversation dispatch are still being
implemented. Installed homes and release evidence remain untouched.

### Initial Function-Tool Consent Packet And Live Preparation — 2026-09-07

The existing challenge ceremony now has an exact transient function-tool
variant with separate prepare-request, plan, packet, result and decision tags
and a separate plan HMAC domain. Its full ordered tool inventory and saved
profile revision are committed alongside the existing Agent, model, computer,
request, presenter and policy facts. The profile identity must match the
conversation request. Legacy tags still reject the new fields, mixed envelopes
are rejected, and durable challenge storage still receives only the existing
content-free metadata. The exact field inventories are in ADR-159's companion.

This first variant accepts per-operation tool selections with disabled Memory
and absent native image/Web selections. It creates no typed Run delegation
allowance. The trusted terminal renderer explains definition/result egress,
separate operation approval, unclassified remote effects and untrusted tool
content, displays every scalar, and excludes the token. The shared durable CLI
CAS selects the matching exact decision schema and retains its single-winner
readback and uncertain-outcome behavior.

`prepare_function_tool_initial_consent` now joins the actual saved revision,
mounted Agent/model/typed or remote selections, and selected computer into that
packet. Its currentness check re-resolves the exact roles and resource, checks
expiry and owner thread, and rejects a substituted tool inventory or computer
plan even if its transient HMAC is otherwise valid. It creates no durable
challenge, grant, Job, Run, worker or effect. A disposable integration joins its
packet to the real challenge store and CLI decision/readback without creating
another Run or calling a provider. The submitted conversation metadata in this
fixture is synthetic; public turn materialization and launch remain separate.

Shared legacy scalar checks moved into the existing challenge primitives; the
function-tool validation lives in the existing tool domain. No package or file
budget increased, and the old 1,040-line plan-module exception was removed.
Initial architecture attempts exposed the exact direct-child budget and mixed
hub/leaf restriction; their failure logs are retained. The final organization
passes both restrictions and preserves the existing public import path.

Verification (all commands used `.venv/bin/python -B -m unittest`):

- The initial exact-variant reproduction failed one test with two subtest
  errors in 0.017 seconds. The first fix passed it in 0.071 seconds.
- The final domain/presenter command covered
  `tests.unit.kernel.domain.agents.test_function_tool_initial_challenges`,
  `test_sequential_run_challenges`, `test_sequential_run_verified_web_transition`,
  `test_sequential_response_construction_challenge_plans`,
  `test_sequential_response_construction_challenge_states`, and
  `tests.unit.app.cli.test_sequential_response_construction_initial_challenge_presenter`:
  45 tests passed in 0.612 seconds.
- The application command covered
  `tests.integration.agents.function_tool_preparation.test_initial_consent`, plus
  `tests.integration.agents.runs.test_sequential_agent_initial_challenge.SequentialAgentInitialChallengeTests.test_exact_phrase_is_one_atomic_consumption_and_one_use_custody`,
  and `tests.integration.agents.runs.test_sequential_agent_challenge_transaction_boundaries.SequentialAgentChallengeTransactionBoundaryTests` methods
  `test_approval_waiting_for_write_lock_cannot_use_stale_prelock_time` and
  `test_approval_strict_readback_failure_is_outcome_unknown`:
  seven tests passed in 79.129 seconds.
- After the final module organization, the same 45 domain/presenter checks plus
  `tests.architecture.repository.test_repository_architecture_policy`,
  `tests.architecture.capabilities.test_accepted_agent_tools_adrs`,
  `tests.architecture.repository.test_import_and_core_boundaries`, and
  `tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli`
  passed all 96 tests in 23.913 seconds. The actual saved-profile preparation,
  durable approval and readback scenario was rerun separately afterward.

Evidence is `/private/tmp/branespace-mcp-function-tool-initial-consent-*.log`.
Discovery records 8,554 tests in 902 modules; it is not a suite run. Changed-file
Ruff, formatting and whitespace checks pass. This is focused R&D evidence, not
release qualification. Actual function-tool consent consumption with current
grants, ordinary conversation execution/publication and all remaining tools/MCP
and OAuth work continue. No installed home, saved credential, paid model,
dependent pin or release artifact was changed.

### Initial Function-Tool Authority And Atomic Consumption — 2026-09-07

The first unauthenticated MCP path now captures the complete exact model-tools,
conversation-context v3, Agent-use and MCP leaf grants from the actual prepared
Profile. Capture is read-only: absent or revoked grants are rejected, not
created or renewed. The existing guarded consumption snapshot holds the current
runtime participants and grant records plus the exact live function-tool consent
preparation. Static contract stewards retain their existing declarative-package
checks; they are not incorrectly required to be runtime participants.

The existing consumption transaction now requires that live preparation for a
v2 function-tool binding. After obtaining its SQLite write slot, it checks the
captured grants/activations/resource state and revalidates the exact approved
packet, saved Profile, sources, connections, model and computer. A changed
Profile invalidates the approval before Job, Run or delegation creation. The
same transaction still consumes the approved challenge and creates the canonical
zero-Move Run prefix; there is no fixture-consent bypass on this path. The
production caller must retain its mounted-runtime operation scope through this
transaction, as the focused integration does.

Four real disposable integration cases prove missing-grant rejection without
writes, exact grant capture, revocation without renewal, rejection of a missing
live fence, one successful production consumption with a running/zero-Move
inspection result, refusal of a duplicate consumption, and Profile replacement
after capture with no new lifecycle. These use synthetic conversation metadata,
loopback MCP catalog discovery and the real durable CLI-decision path; they do
not launch an Agent worker or claim an ordinary conversation submission.

```sh
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_initial_authority
.venv/bin/python -B -m unittest tests.integration.agents.runs.test_sequential_agent_consumption_authority_fence.SequentialAgentConsumptionAuthorityFenceTests.test_approved_production_consumption_rejects_both_omitted_seals tests.integration.agents.runs.test_sequential_agent_consumption_authority_fence.SequentialAgentConsumptionAuthorityFenceTests.test_model_grant_revoked_before_begin_invalidates_zero_lifecycle tests.integration.agents.runs.test_sequential_agent_consumption_authority_fence.SequentialAgentConsumptionAuthorityFenceTests.test_grant_writer_after_begin_waits_until_consumption_commit
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The four new integration cases pass in 119.827 seconds. Three legacy production
approval/grant-race cases pass in 112.162 seconds after an existing fixture was
updated to explicitly pass its absent image/Web selections to the already
required currentness API. Before that fixture repair, a six-case compatibility
command passed the two architecture checks and guarded-snapshot check, but those
three integration cases failed during fixture setup (116.508 seconds). Its
failure log is retained. The initial grant-capture diagnostic also caught the
incorrect runtime-steward assumption; the corrected two capture cases passed
in 60.301 seconds before the consumption tests were added.

Evidence is `/private/tmp/branespace-mcp-function-tool-initial-authority*.log`
and `/private/tmp/branespace-mcp-function-tool-initial-consumption*.log`.
Discovery records 8,558 tests in 903 modules, not a full-suite run. Changed-file
Ruff, formatting and whitespace checks pass. This remains focused R&D evidence.
The managed initial-consent owner, public preparation/start, worker composition,
active conversation provenance/publication, typed scopes, retained roles,
remaining management surfaces, bearer custody and OAuth are still required.
No installed home, saved credential, paid service, dependent pin or release
qualification was used.

### Managed Function-Tool Initial Consent Owner — 2026-09-07

R&D mode. The controlling-terminal consent path now retains one actual saved
Profile/computer preparation on its host thread through challenge persistence,
the trusted presenter, atomic consumption, strict readback, and a single launch
claim. It uses the existing durable challenge state machine, computer-owner
replacement registry, and lifecycle initializer. It introduces no new durable
object or approval schema and does not use the fixture consumption seam.

Preparation requires the complete current grant set without granting anything.
The owner holds and transfers an actual mounted runtime operation scope. The
launch custody correlates the consumed challenge with the initialized session
and uses the delegation expiry read back from the consumption transaction.
Both owners reject copying, serialization, foreign-thread claims, and repeated
claims. Denial, expiry, replacement, missing authority, and stale Profile
preparation create no new Run through this path. Local cleanup revokes the
computer preparation and discards the owner's private packet references.

After initialization commits, readback or custody-transfer loss is explicitly
`outcome_unknown`; it neither authorizes retry nor fabricates a terminal Run.
Registration loss after the prepared challenge commits is likewise uncertain.
The focused tests inspect the actual durable challenge and Run projection,
including one running Run with zero Moves after a lost consumed readback.

Verification:

```text
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_initial_owner
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_initial_owner.FunctionToolInitialOwnerTests.test_profile_changed_in_terminal_cannot_create_a_run
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The first test reproduced the missing owner as an import failure. Its implemented
positive scenario passed in 34.027 seconds. The eight-case regression run took
240.138 seconds: seven passed, while the stale-Profile case incorrectly asserted
that the fixture had no pre-existing Job. Its assertion now compares the actual
Job inventory before and after the consent attempt; that focused rerun passed
in 27.276 seconds. The focused architecture
and application-boundary checks passed, 2 tests in 12.497 seconds. Ruff and
format checks cover all three new Python modules; inventory discovery records
8,566 tests in 904 modules and raises no source-size or layout allowance.
The positive scenario was rerun after serializing concurrent launch-custody
cleanup and passed in 33.646 seconds; it also verifies that private references
are discarded after close.

Logs are disposable `/private/tmp/branespace-mcp-function-tool-initial-owner-*.log`.
All provider traffic uses disposable local fixtures and synthetic data; no
saved API key, real account, main checkout, or user home was used. Worker
composition, controlling-terminal per-operation tool approval, public initial
preparation/start, and active Turn/Run provenance still need their joins. These
are focused R&D results, not ordinary conversation-submission eligibility or
release qualification.

### Controlling-Terminal Function-Tool Operation Consent — 2026-09-07

R&D mode. The accepted `local.cli` operation-approval branch now uses a fresh
Run-owned presenter identity and the existing canonical approval record, CAS,
budget reservation, invocation seal, and MCP executor. It grants no authority
and accepts no caller-supplied approval Boolean. Core renders the complete
escaped arguments and destination, then the controlling terminal requires the
exact `APPROVE TOOL <prepared-approval digest>` phrase. CLI records keep the
Web-proof digest null. CLI and Web presenter types reject each other's owners.

The Run thread rechecks the exact proposal, rendering, grants, binding,
catalog, and deadlines after terminal input and before the approval CAS.
Denial, noninteractive use, expiry, and leaf revocation produce acknowledged
pre-Move refusals. Lost approved readback remains uncertain and cannot dispatch
or retry. One bounded timer interrupts terminal input at the local monotonic
deadline without writing durable state. Local close also wakes a waiting
terminal and retires its private pending references on the Run thread; durable
Run/turn cancellation remains a separate unfinished join.

The actual v2 worker, live host currentness, callback delivery, tool approval,
MCP invocation, and model continuation also pass together using the CLI
presenter. That test retains the older explicit fixture initial-session seam;
it does not claim the managed initial-owner/worker composition is finished.
The presenter lives with the Run-specific function-tool host so that the
shared `agent_tools` package remains within its existing direct-child limit.
No package budget, durable schema, old Web proof, or kernel authority changed.

Verification:

```text
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_cli_review
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_cli_review tests.integration.agents.function_tool_approval.test_remote_review.RemoteToolOperationReviewTests.test_exact_rendering_and_real_web_decision_drive_three_completed_moves tests.integration.agents.function_tool_approval.test_remote_review.RemoteToolOperationReviewTests.test_lost_approved_readback_cannot_publish_consent_or_retry
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_cli_worker
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_cli_review.FunctionToolCliReviewTests.test_local_close_wakes_pending_terminal_and_does_not_dispatch tests.integration.agents.function_tool_approval.test_cli_review.FunctionToolCliReviewTests.test_noninteractive_use_invalidates_the_proposal_without_a_tool_move tests.integration.agents.function_tool_approval.test_cli_worker
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The initial scenario reproduced the missing presenter as an import failure;
its implemented MCP/model round trip passed in 27.927 seconds. The 10-case
CLI/Web regression run took 240.110 seconds: 8 passed and 2 fixture cases
incorrectly passed text to the terminal's fixed-message exception constructors.
After correcting those constructors, both cases and the final worker route
passed, 3 tests in 93.962 seconds. The initial worker check passed in 49.118
seconds. The first architecture run had 19 passes and one package-layout
failure in 13.120 seconds; moving the new presenter resolved that failure,
with all 20 checks passing in 12.956 seconds. Ruff and formatting checks cover
all changed Python files. Inventory discovery records 8,575 tests in 906 modules.

Logs are disposable `/private/tmp/branespace-mcp-function-tool-cli-*.log`.
All terminal decisions and provider responses are synthetic; network traffic
uses disposable local fixtures. No saved API key, real account, user home,
main checkout, release artifacts, or exhaustive qualification was used.

### Atomic Function-Tool Turn And Run Binding — 2026-09-07

R&D mode. Initial consumption now requires the existing canonical Running
conversation turn, its accepted-event and dispatch-generation claim, and the
exact saved Profile, Agent, and model selection. The same transaction creates
the zero-Move Job/Run/delegation, consumes the initial approval, appends
`kernel.conversation.turn.agent_run_bound`, and CAS-updates the existing turn
projection. The event contains only the closed correlation metadata frozen by
ADR-159's dated clarification and reciprocal ADR-134/register updates.

This needs no new table or migration. Dispatch and mounted host generation
remain separate identities. Strict Root, consumed-challenge, and canonical
turn readbacks precede transfer; the one-use launch custody retains the updated
turn claim and rechecks it before launch. Missing or foreign claims refuse
capture, cancellation before consumption invalidates approval without a Run,
and cancellation after consumption refuses launch. No refusal grants a retry.

Inspection joins the consumed challenge and binding event even with zero
Moves. An erased projected link cannot hide that canonical association.
Restart retains the Job/Run identifiers and reports turn execution uncertainty
while leaving the actual Running Job/Run and zero-Move prefix intact. It adds
no invented tool receipt, settlement, output, or resource quarantine. Existing
Move-bearing execution relations and historical terminal inspection remain
unchanged. The managed worker/coordinator, public submission, retained roles,
and durable cancellation after worker launch are still pending joins.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_initial_authority.FunctionToolInitialAuthorityTests.test_production_consumption_requires_the_live_fence_and_creates_one_zero_move_run
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_binding
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_binding.FunctionToolTurnBindingTests.test_cancellation_after_capture_invalidates_approval_without_a_run tests.integration.agents.function_tool_preparation.test_turn_binding.FunctionToolTurnBindingTests.test_cancellation_after_consumption_refuses_the_managed_launch_claim tests.integration.agents.function_tool_preparation.test_turn_binding.FunctionToolTurnBindingTests.test_erased_projection_link_cannot_hide_canonical_turn_run_ownership
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_binding.FunctionToolTurnBindingTests.test_cancellation_after_capture_invalidates_approval_without_a_run tests.integration.agents.function_tool_preparation.test_turn_binding.FunctionToolTurnBindingTests.test_cancellation_after_consumption_refuses_the_managed_launch_claim
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_initial_owner.FunctionToolInitialOwnerTests.test_terminal_consent_transfers_exact_custody_once_with_consumed_expiry tests.integration.agents.function_tool_preparation.test_initial_owner.FunctionToolInitialOwnerTests.test_consumed_readback_loss_preserves_one_running_zero_move_run_without_retry tests.integration.agents.function_tool_approval.test_turn_inspection.FunctionToolTurnInspectionTests.test_terminal_uncertain_turn_classifies_only_its_unclosed_dispatch tests.integration.agents.function_tool_approval.test_turn_inspection.FunctionToolTurnInspectionTests.test_completed_turn_keeps_known_tool_limitations_and_bounded_receipt_cursor
.venv/bin/python -B -m unittest tests.unit.kernel.domain.agents.test_function_tool_initial_challenges tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.repository.test_accepted_durable_agent_session_adr tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_contains_only_accepted_adrs tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
```

The initial real-interface case reproduced the missing turn id in 33.779
seconds. Two iterations exposed the canonical timestamp composition and the
older four-event initialization readback before the exact scenario passed in
33.603 seconds. The six-case regression run took 195.487 seconds: three passed,
two lacked the conversation service's inert source declarations, and one
fixture attempted a foreign-key-invalid projection edit. The corrected erasure
case passed in the three-case follow-up (94.087 seconds); both cancellation
cases then passed in 66.743 seconds after using the parent source root required
by discovery. The four existing custody/terminal cases passed in 164.148
seconds. All 36 focused contract, ADR, and architecture checks passed in 12.742
seconds; the final repository policy check passed in 11.163 seconds. Ruff,
formatting, diff checks, and inventory discovery cover the final
change; inventory records 8,583 tests in 907 modules.

A temporary diagnostic runner accidentally selected broad discovery and was
interrupted with SIGINT. Its partial output supplies no pass, qualification,
or release evidence. The explicit focused commands above resumed the R&D loop.
Logs are disposable `/private/tmp/branespace-mcp-function-tool-turn-binding-*.log`.
The final integrated rehearsal and release qualification remain unrun. No
saved API key, live account, user home, main checkout, provider pin, or release
artifact was used or changed.

### Managed Function-Tool Execution And Turn Publication — 2026-09-07

R&D mode. One consumed CLI launch custody now composes the actual plugin
worker, sealed Profile and current grants, Run-owned arguments and results,
model Moves, exact controlling-terminal operation approval, MCP dispatch,
frozen callback facts, worker termination proof, and aggregate Run closure.
The current canonical turn fences model and tool admission and delivery.
Foreign-thread calls cannot consume or close the owner's custody; successful
and uncertain executions retire the one-use launch and transient content.

The application turn operation joins that execution to the existing
conversation writer. A successful response needs fresh exact bound-Run and
final-Move proof before publication and canonical terminal readback before
return. Known model failure records the real failed tail without an answer.
Unknown tool effects keep their actual Running prefix and expose only the
corresponding Run's resource quarantine. A failed read can omit an unproven
tail selector while the early canonical binding retains the exact Run.

Publication is attempted once. Lost commit acknowledgement can resolve through
canonical readback without a second publication; unavailable terminal readback
returns uncertainty without replay. A completed Run remains completed when
publication is uncertain, and a cancellation after Run closure withholds the
answer while retaining the settled Run. These are the existing ADR-134
separate turn-publication and effect outcomes. No new state or schema is added.
The completion proof was extracted from the session command service; its
existing line exception decreased from 3,848 to 3,817.

Focused commands for the completed slice:

```text
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_binding.FunctionToolTurnBindingTests.test_bound_turn_cancellation_revokes_live_model_and_tool_admission
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_completed_run_publishes_its_object_backed_answer_and_turn_graph tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_cancellation_after_run_closure_withholds_output_and_preserves_known_run
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_completed_run_publishes_its_object_backed_answer_and_turn_graph tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_invalid_model_result_closes_the_actual_failed_move_without_output tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_uncertain_remote_effect_keeps_the_actual_running_prefix_without_retry
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_publication_acknowledgement_loss_reads_back_without_republishing tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_missing_run_readback_preserves_binding_without_inventing_a_tail tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_terminal_readback_loss_releases_no_answer_or_reexecution tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_publication_failure_keeps_completed_run_known_and_withholds_output
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_live_currentness.FunctionToolLiveCurrentnessTests.test_actual_live_boundary_allows_one_consented_worker_tool_round_trip tests.integration.agents.function_tool_approval.test_terminalization.FunctionToolTerminalizationTests.test_actual_model_tool_model_run_closes_once_after_clean_worker_and_frozen_callbacks tests.integration.agents.runs.test_sequential_agent_consumption_authority_fence.SequentialAgentConsumptionAuthorityFenceTests.test_grant_writer_after_begin_waits_until_consumption_commit
.venv/bin/python -B -m unittest tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_sequential_completion_publishes_with_optional_v5_tool_bindings tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_sequential_completion_maps_commit_and_rollback_uncertainty_exactly
.venv/bin/python -B -m unittest tests.unit.app.services.agent_sessions.test_sequential_completion
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The bound-currentness case passed in 39.406 seconds. The initial coordinator
round trip passed in 68.924 seconds and its five-case regression in 276.732
seconds. The two publication cases passed in 138.525 seconds; after joining
the managed turn entry point, its three success/failure/unknown cases passed
in 176.027 seconds and all four publication fault cases in 267.581 seconds.
The three existing runtime/consumption checks passed in 139.854 seconds, the
two existing publication checks in 39.258 seconds, and all three completion
proof unit checks passed. The final five architecture checks passed in 24.447
seconds. Ruff, formatting, and diff checks cover the changed Python files;
inventory discovery records 8,595 tests in 908 modules.

Logs remain disposable `/private/tmp/branespace-mcp-function-tool-coordinator-*.log`,
`/private/tmp/branespace-mcp-function-tool-managed-turn-*.log`, and
`/private/tmp/branespace-mcp-function-tool-bound-currentness-first.log`.
The first managed composition is CLI, disabled Memory, and remote tools. The
fixture supplies an already accepted canonical turn; public submission and
canonical input construction, cancellation during execution, retained
Memory/native/typed/computer/artifact roles, Web and management surfaces,
credentials, OAuth, and the complete disposable rehearsal remain required.
No saved API key, live account, main checkout, provider pin, release artifact,
or exhaustive qualification was used or changed.

### Durable Cancellation After Bounded Function-Tool Work — 2026-09-07

R&D mode. The managed CLI composition now observes the exact canonical turn's
cancellation request. New model/tool admission and worker delivery remain
fenced. After the bounded callback returns and the actual worker is reaped,
the same owner uses the existing cancellation reservation, delegation-revocation
CAS, revocation readback, one-use continuation, and aggregate terminalizer.
The function-tool cancellation composition requires its exact connection and
unit of work; the existing sequential cancellation path keeps its ownership.

A completed model Move can close as cancelled without a tool proposal or
dispatch. A known MCP response already in flight may settle after cancellation,
but cannot reach the worker or another model request. The journal's distinct
settlement readback requires an acknowledged canonical dispatch marker and the
same selected authority, grant, Profile, network, presenter, and deadline
checks. Only the exact turn cancellation is allowed to outlive admission;
ordinary reservation, dispatch, and model release still require Running.

Content-free refusal receipts likewise survive cancellation during an exact
operation review. Their writer still proves the actual no-Move source and
terminal approval; it cannot report a pending approval as a refusal. Unknown
remote effects and lost revocation readback remain unknown with the actual
Running prefix and revoked delegation. They create neither a cancelled claim,
invented settlement, nor retry. Existing late-cancellation publication retains
its separately known Run outcome.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_cancellation.FunctionToolCancellationTests.test_cancel_before_tool_admission_closes_known_run_without_remote_effect
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_cancellation.FunctionToolCancellationTests.test_cancel_after_dispatch_preserves_known_effect_without_delivering_result
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_cancellation
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_cancellation.FunctionToolCancellationTests.test_cancel_during_operation_review_records_refusal_without_dispatch
.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_invocation_journal.ToolInvocationJournalTests.test_settlement_revalidation_cannot_replace_dispatch_or_skip_canonical_marker tests.integration.agents.function_tools.test_invocation_journal.ToolInvocationJournalTests.test_read_only_operation_revalidation_requires_authority_and_exact_canonical_prefix tests.integration.agents.function_tools.test_invocation_journal.ToolInvocationJournalTests.test_late_pre_dispatch_denial_settles_failed_without_crossing_fence
.venv/bin/python -B -m unittest tests.integration.agents.runs.test_sequential_agent_cancellation_currentness.SequentialAgentCancellationCurrentnessTests.test_exact_fence_is_reason_gated_transaction_bound_and_computer_aware tests.system.agents.runs.test_sequential_agent_live_cancellation.SequentialAgentLiveCancellationSystemTests.test_cancellation_during_model_effect_finishes_effect_then_cancels
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_consumed_turn_runs_three_real_moves_and_releases_output_after_closure tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_denial_returns_to_model_and_closes_without_a_tool_move tests.integration.agents.function_tool_preparation.test_turn_binding.FunctionToolTurnBindingTests.test_bound_turn_cancellation_revokes_live_model_and_tool_admission tests.integration.agents.function_tool_approval.test_live_currentness.FunctionToolLiveCurrentnessTests.test_actual_live_boundary_allows_one_consented_worker_tool_round_trip
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_rejection_receipts.FunctionToolRejectionReceiptTests.test_denial_and_disabled_reuse_are_durable_and_cannot_be_invoked tests.integration.agents.function_tool_approval.test_rejection_receipts.FunctionToolRejectionReceiptTests.test_lost_rejection_acknowledgement_stops_without_a_tool_move_or_refusal_frame tests.integration.agents.function_tool_approval.test_rejection_receipts.FunctionToolRejectionReceiptTests.test_pending_approval_cannot_be_reported_as_a_rejection
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
```

The first cancellation-before-admission reproduction failed as expected in
46.600 seconds. The initial composition still returned unknown in 47.598
seconds; a single explicitly constructed diagnostic test (48.385 seconds)
isolated the transaction-affinity gap. Reusing the exact owner unit of work
made that scenario pass in 47.776 seconds. Cancellation after dispatch first
reproduced the settlement/admission gap in 59.630 seconds, then passed in 61.167
seconds. The five-case regression passed in 265.250 seconds. The added pending
review case reproduced its missing refusal receipt in 51.503 seconds and
passed after the metadata fence correction in 51.191 seconds.

All three journal checks passed in 30.165 seconds, both previous cancellation
checks in 23.957 seconds, all four runtime compatibility checks in 218.083
seconds, and all three previous refusal-receipt checks in 128.851 seconds.
The five focused architecture checks passed in 23.480 seconds and the final
inventory/policy check in 11.460 seconds. Ruff, formatting, and diff checks
cover the changed Python files. Inventory discovery records 8,602 tests in
909 modules; the new assignment was sorted before the final discovery.

Logs are disposable `/private/tmp/branespace-mcp-function-tool-managed-cancellation-*.log`.
This synchronous composition completes cancellation after the current bounded
callback and terminal wait return; prompt wake-up and public execution/control
surfaces remain separate joins. Canonical input/Profile preparation, retained
roles, credentials, OAuth, and the complete disposable rehearsal remain
required. No saved key, live account, main checkout, provider pin, release
artifact, or exhaustive qualification was used or changed.

### Canonical Submitted Input At Initial Consent — 2026-09-07

R&D mode. Initial authority capture, consumption, and the managed launch claim
now prove the submitted message and conversation branes, their canonical
creation and content/membership relation events, and the exact bounded object
bytes. The submitted text blocks must equal the approved request goal in their
original order. A foreign goal cannot borrow a real turn's identifiers.
Missing or corrupt content and contradictory relation projections refuse
authority. Input lost after capture invalidates consumption without a Run;
input lost after consumption refuses launch and retains the actual bound
zero-Move Run. The managed consent fixture now uses an object-backed message.

The prior inspection compatibility cases also exposed an import cycle in the
publication proof when inspection starts in a fresh process. Resolving that
inspection function at proof use fixes the cycle without weakening the proof.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_input.FunctionToolTurnInputTests.test_foreign_goal_cannot_borrow_an_exact_canonical_turn_claim
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_input.FunctionToolTurnInputTests.test_foreign_goal_cannot_borrow_an_exact_canonical_turn_claim tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_completed_run_publishes_its_object_backed_answer_and_turn_graph
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_input
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_initial_authority.FunctionToolInitialAuthorityTests.test_production_consumption_requires_the_live_fence_and_creates_one_zero_move_run tests.integration.agents.function_tool_approval.test_turn_inspection
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_approval.test_turn_inspection.FunctionToolTurnInspectionTests.test_completed_turn_keeps_known_tool_limitations_and_bounded_receipt_cursor tests.integration.agents.function_tool_approval.test_turn_inspection.FunctionToolTurnInspectionTests.test_terminal_uncertain_turn_classifies_only_its_unclosed_dispatch
.venv/bin/python -B -m unittest tests.unit.app.services.agent_sessions.test_sequential_completion
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
```

The changed-goal reproduction first failed as expected in 29.402 seconds.
The corrected goal check and complete managed publication passed together in
94.679 seconds. All five input regression cases passed in 154.811 seconds.
The four compatibility cases exposed two fresh-process import failures in
143.804 seconds; both exact failed cases passed after the import correction in
88.650 seconds. All three publication-proof unit cases passed in 0.000 seconds.
The five focused architecture checks passed in 23.000 seconds; the final
policy/inventory check passed in 11.556 seconds. Ruff, formatting, and diff
checks cover this slice. Discovery records 8,607 tests in 910 modules.

Logs are disposable `/private/tmp/branespace-mcp-function-tool-turn-input-*.log`.
This proves current submitted text, not the still-unjoined canonical history,
workspace, or accepted artifact inputs. Public preparation/submission, retained
roles, prompt cancellation controls, credentials, OAuth, and the complete
disposable rehearsal remain required. No saved key, live account, main
checkout, provider pin, release artifact, or exhaustive qualification was used
or changed.

### Canonical History And Workspace Preparation — 2026-09-07

R&D mode. The managed CLI request builder now accepts an exact claimed turn,
prepared Profile, and computer. It reads the stored goal, selects completed
history with the existing bounded whole-pair algorithm, records the existing
content-free context-selection event, and creates the turn's private operation
workspace. Both the exact tool-aware model grant and context-egress v3 grant
are checked from canonical grant events before content materialization. The
complete preparation runs within the mounted runtime's active operation scope.

The selection-event validator now admits the two Accepted function-tool
profiles without changing its schema, limits, or content-free fields. The two
conversation runtimes share only the existing closed metadata serializers.
Initial capture, consumption, and launch verify the unique selection event,
its dispatch/binding ordering, the selected object-backed history, current
Profile context owner, exact metadata, and actual private workspace custody.
Substituted context or paths, missing selected objects, duplicate selection
events, and replaced output directories cannot initialize a Run. A lost
selection commit acknowledgement remains distinct uncertainty; the committed
event is retained and preparation cannot silently replay it.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_context.FunctionToolTurnContextTests.test_current_function_profile_can_attest_bounded_empty_history
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_context.FunctionToolTurnContextTests.test_builder_uses_stored_goal_and_real_workspace_without_starting_a_run tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolCoordinatorTests.test_completed_run_publishes_its_object_backed_answer_and_turn_graph
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_context.FunctionToolTurnHistoryTests
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_context.FunctionToolTurnContextTests
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_turn_context.FunctionToolTurnContextTests.test_lost_selection_acknowledgement_preserves_the_event_without_replaying_it
.venv/bin/python -B -m unittest tests.unit.agents.runs.test_context_selection_event_schema tests.unit.app.services.agent_sessions.test_sequential_presenter_binding tests.integration.agents.sessions.test_context_selection_event_schema tests.integration.agents.sessions.test_conversation_history_limits
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_initial_owner.FunctionToolInitialOwnerTests.test_terminal_consent_transfers_exact_custody_once_with_consumed_expiry tests.integration.agents.function_tool_preparation.test_turn_input tests.integration.agents.function_tool_preparation.test_cancellation.FunctionToolCancellationTests.test_cancel_after_dispatch_preserves_known_effect_without_delivering_result
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
```

The actual session selector first reproduced the missing profile admission in
26.900 seconds and passed after correction in 27.049 seconds. The request
builder and managed publication passed together in 103.277 seconds. A real
completed predecessor Run then supplied exactly one user/assistant context
pair while preserving the new goal's whitespace; that case, including loss of
a selected prior object, passed in 85.573 seconds. All six context/workspace
regressions passed in 190.714 seconds, and the added lost-acknowledgement case
passed in 26.992 seconds. The 24 schema, legacy presenter, and bounded-history
checks passed in 10.013 seconds. All seven managed-consent, submitted-input,
and in-flight cancellation compatibility checks passed in 247.675 seconds.
The five focused architecture checks passed in 22.723 seconds and the final
policy/inventory check in 11.154 seconds. Ruff, formatting, and diff checks
cover the changed sources. Discovery records 8,616 tests in 911 modules.

Logs are disposable `/private/tmp/branespace-mcp-function-tool-turn-context-*.log`.
The base managed fixture explicitly seeds only an empty history event; the
production selector and its conjunctive grants have separate real-interface
coverage. This builder currently admits text inputs with disabled Memory and
no native image/Web role. Public Profile submission/execution, retained
artifact/Memory/native/computer roles, prompt cancellation controls, typed
tools, credentials, OAuth, and the complete disposable rehearsal remain
required. No saved key, live account, main checkout, provider pin, release
artifact, or exhaustive qualification was used or changed.

### Public Application Submission And Foreground Claim — 2026-09-07

R&D mode. `submit_function_tool_cli_turn` accepts an exact prepared saved
Profile and atomically claims the new conversation turn for its foreground
owner. The ordinary submission and worker now share their existing acceptance
and claim writers with this application entry. No committed queued interval
allows the legacy worker to claim a function-tool turn. A duplicate request
returns the existing turn without another execution claim. Profile replacement
before acceptance or before commit rolls back acceptance and idempotency.

An actual application submission now completes preparation, controlling-terminal
consent, model/tool/model execution, three durable Moves, and object-backed
conversation publication. A fault in the real claim writer proves acceptance
and idempotency roll back together. A lost rollback acknowledgement reproduced
an incorrect unavailable classification; the shared submission writer now
preserves transaction uncertainty without replaying the claim.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_acceptance_is_idempotent_busy_safe_and_restart_readable tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_explicit_standard_v5_sequential_preset_is_sealed_for_the_turn tests.integration.agents.sessions.test_agent_sessions.DurableAgentSessionServiceTests.test_sequential_turn_rejects_companion_replaced_before_acceptance tests.integration.agents.sessions.test_http_sequential_presenter_preflight tests.integration.agents.sessions.test_cli_agent_sessions.CliDurableAgentSessionTests.test_create_submit_list_and_show_share_the_core_service
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_submission.FunctionToolSubmissionTests
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_submission.FunctionToolSubmissionTests.test_lost_rollback_acknowledgement_is_unknown_without_a_replayed_claim
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_submission.FunctionToolSubmissionTests.test_lost_rollback_acknowledgement_is_unknown_without_a_replayed_claim tests.integration.agents.function_tool_preparation.test_submission.FunctionToolPublicRunTests
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The five legacy checks passed after extraction in 47.167 seconds and again
after the complete change in 48.691 seconds. The first two submission cases
passed in 52.744 seconds. The lost-acknowledgement reproduction errored as
expected in 17.946 seconds; its corrected case and the complete public
application Run passed together in 93.312 seconds. All four submission
regressions passed in 90.292 seconds. The five focused architecture checks
passed in 21.860 seconds. Ruff, formatting, and diff checks cover the changed
sources. Discovery records 8,621 tests in 912 modules. The existing session
commands line exception decreased from 3,817 to 3,472.

Logs are disposable `/private/tmp/branespace-mcp-function-tool-submission-*.log`.
This is the public application entry; CLI parser, HTTP, and Shell execution
routing and production host preparation still require integration. Retained
roles, prompt cancellation controls, typed tools, source/catalog/grant
management, credentials, OAuth, and the complete disposable rehearsal remain
required. No saved key, live account, main checkout, provider pin, release
artifact, or exhaustive qualification was used or changed.

### Durable Gateway Choice Before Catalog Authority — 2026-09-07

R&D mode. The explicit remote-client choice now has canonical selected/cleared
events and a brane for one source and connection. Both normalized source/client
records remain independent. Exact revision CAS, original connection-event
provenance, bounded metadata, and a typed relation make the choice inspectable
and rebuildable after restart. The existing options owner performs explicit
save/clear with command idempotency. Saving uses a fresh exact option and keeps
the entire transaction within mounted operation custody; clearing needs no
live provider. No new table, migration, credential, grant, or network effect
was added.

Catalog grant inspection now requires this saved choice. Its exact revision
stays captured through grant authorization and catalog currentness. Clearing
and reselecting identical source/client metadata cannot revive prior
requirements or transient catalog definitions. Existing durable grant scopes
are independently preserved. Explicit fixture saves now precede catalog
authority, discovery, Profile selection, and the complete public conversation.

ADR-159, its existing companion, the Current Decision Spine, and executable
conformance checks clarify this already-required persistent choice. The
admission gate does not justify another ADR number: the durable ownership and
explicit-selection decision already exist; the missing closed events and CAS
mechanics belong to that boundary. No normalized source/client schema, OAuth
registration identity, or retired ADR identity changed.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_client_selections.RemoteClientSelectionTests.test_saved_choice_restarts_as_intent_and_duplicate_cannot_reverse_clear
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_client_selections
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_client_selections tests.integration.extensions.mcp_gateway.test_catalog_authority
.venv/bin/python -B -m unittest tests.contract.tools.test_client_selections tests.architecture.capabilities.test_accepted_agent_tools_adrs
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_catalog_operations tests.integration.extensions.mcp_gateway.test_catalog_discovery tests.integration.agents.function_tools.test_remote_catalog_options
.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_submission.FunctionToolPublicRunTests
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_client_selections.RemoteClientSelectionTests
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The first real-connection case exposed incorrect UUID validation of existing
`conn_` identities in 9.511 seconds; the implementation and exact schema now
retain that established identity. The first four-case run found a fixture
attempting to update the append-only event log in 10.308 seconds; the corrected
adversarial case appends a foreign-actor fact. All four cases then passed in
10.178 seconds. All 18 selection/catalog-authority cases passed in 37.326
seconds, and all 23 contract/ADR checks passed in 1.047 seconds. All 34 catalog
journal, discovery, and saved-Profile compatibility cases passed in 119.102
seconds. The complete public model/tool/model conversation passed in 77.374
seconds. The final five persistence regressions passed in 10.279 seconds,
including a caught relation-write failure that leaves no partial choice in its
caller's still-open transaction. Discovery records 8,632 tests in 914 modules.
The five focused architecture checks passed in 24.380 seconds. Ruff,
formatting, and diff checks cover all changed Python sources and documentation.

Logs are disposable `/private/tmp/branespace-mcp-client-selection-*.log`.
Public source/client/catalog routes and production host ownership remain to be
joined; this slice does not claim CLI/Shell readiness or cold-start execution
of a saved MCP Profile. Retained roles, prompt cancellation controls, typed
tools, credentials, OAuth, and the complete disposable rehearsal remain
required. No saved key, live account, main checkout, provider pin, release
artifact, or exhaustive qualification was used or changed.

### HTTP Client Choice And Shared Catalog Ownership — 2026-09-07

R&D mode. The authenticated local HTTP surface now exposes source-specific
remote-client options and saved-choice GET, PUT, and DELETE commands. Requests
contain only bounded selectors, exact choice revisions, and command keys.
Responses contain bounded labels and saved selected/cleared intent; they expose
no endpoint, credentials, raw source/client records, or execution readiness.
HTTP authority precedes body/query work, schemas reject unknown authority
fields and duplicate inputs, and success/conflict/uncertainty use no-store
responses with fixed diagnostics.

The existing function-tool Profile endpoint now owns one remote setup endpoint
and its catalog owner on the same mounted runtime. Profile options use that
same catalog object. The existing lifespan close hook closes Profile options,
remote catalog custody, and the catalog-authority owner before runtime teardown.
This adds no service to the kernel, runtime-global registry, daemon, database,
or new server-process lifecycle.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_http_client_selection.RemoteClientHttpTests.test_http_options_save_inspect_clear_and_duplicate_share_one_durable_choice
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_http_client_selection
.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_http_presets
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The first complete HTTP choice workflow passed in 9.726 seconds. All four
real HTTP regressions passed in 10.980 seconds, including a replacement host
reading saved intent while rejecting old options, strict rejection before
command work, and fixed unknown-outcome presentation. All 12 existing Profile
HTTP and lifecycle checks passed in 53.224 seconds; the actual server test now
checks shared remote catalog identity and shutdown. Existing browser-binding
OpenAPI duplicate-operation-ID warnings remain outside this slice. Discovery
records 8,636 tests in 915 modules.
The five focused architecture checks passed in 23.359 seconds. Ruff,
formatting, and diff checks pass for all changed sources and documentation.

Logs are disposable `/private/tmp/branespace-mcp-client-selection-http-*.log`.
Catalog grant/discovery routes, source inventory/CRUD, public Run controls,
and Shell/CLI setup remain to be joined. Retained roles, typed tools,
credentials, OAuth, and the complete disposable rehearsal remain required.
No saved key, live account, main checkout, provider pin, release artifact,
or exhaustive qualification was used or changed.

### Catalog Grant Commands And HTTP Review — 2026-09-07

R&D mode. Catalog grant review now resolves the explicit saved gateway choice
without silently selecting an available client. It presents the exact source,
connection, endpoint, registered gateway/risk, egress policy, saved-choice
revision, and canonical grant event revision. The authenticated HTTP surface
exposes fresh review, exact-token inspection, authorization and revocation.
Authorization starts no network operation. Bearer sources remain refused until
their recipient and credential custody path is implemented.

Grant commands require the reviewed source/connection, choice and grant
revisions, opaque requirement, and bounded command key. Command reservation,
existing scoped-permission mutation and completion share one transaction.
Duplicate commands return only metadata, including after token expiry or owner
closure, and cannot restore a subsequently revoked grant. Lost acknowledgement
remains unknown; failed transactions roll back both the grant and reservation.
Revocation can still withdraw the exact reviewed old scope without a current
provider. HTTP authenticates before parsing, rejects unknown/duplicate fields,
and returns no-store metadata with fixed errors.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_catalog_authority.RemoteCatalogAuthorityTests.test_real_registered_caller_inspection_grant_reopen_and_revoke_without_network
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_catalog_grant_commands
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_http_catalog_grants.RemoteCatalogGrantHttpTests.test_review_authorize_inspect_revoke_and_retry_do_not_dispatch_or_restore_authority
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_catalog_grant_commands tests.integration.extensions.mcp_gateway.test_http_catalog_grants tests.integration.extensions.mcp_gateway.test_catalog_authority tests.integration.extensions.mcp_gateway.test_http_client_selection
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_catalog_operations tests.integration.extensions.mcp_gateway.test_catalog_discovery tests.integration.agents.function_tools.test_remote_catalog_options tests.integration.agents.function_tool_preparation.test_remote_preparation
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

These passed 1, 4, 1, 24, 39 and 5 tests in 10.328, 11.752, 10.164,
53.782, 216.584 and 24.697 seconds. An initial command used a nonexistent test
class and produced only a loader error; the exact corrected scenario is above.
Discovery records 8,644 tests in 917 modules, without executing the complete
inventory. Changed-file Ruff, formatting and diff whitespace checks pass.
Logs are disposable `/private/tmp/branespace-mcp-catalog-grant-*.log`.

This slice adds no kernel abstraction, storage schema, runtime reload, saved
credential access or live model call. Public discovery, source inventory/CRUD,
Run controls, Shell/CLI setup, retained roles, typed tools, bearer custody,
OAuth and the complete disposable rehearsal remain required. No dependent
repository repin, main-checkout change or release qualification was performed.

### Idempotent Discovery And Public Profile Selection — 2026-09-07

R&D mode. The public discovery command now binds one reviewed source,
connection, saved choice and grant revision to a bounded command key. Its
idempotency reservation and existing catalog-operation reservation commit
atomically before DNS. The registry references the existing operation ID,
which is already the capability invocation ID; it creates no durable identity
or event family. Canonical catalog events remain the outcome evidence.

An in-progress, completed, or restarted duplicate returns metadata about that
same operation without creating a context or invoking the gateway again.
Conflicting keys and stale reviewed revisions reject. Reservation failure
rolls back both records; a lost completion acknowledgement clears response
custody and stays unknown. The one-off CLI service remains available, while
HTTP-origin discovery cannot bypass the idempotent command path.

Authenticated HTTP POST discovery and source-specific GET inspection now use
the existing shared catalog owner. Responses distinguish an observed durable
operation from catalog contents still available in the current host. No raw
catalog, endpoint or provider response enters these operation responses.
Profile options accept at most sixteen unique explicit operation IDs and join
their admitted contents through that same owner. Merely discovering a catalog
does not select a tool. The route inventory below now records the implemented
authority and operation paths rather than the earlier draft paths.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_discovery_commands.CatalogDiscoveryCommandTests.test_successful_request_and_replacement_owner_retry_return_one_operation
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_discovery_commands
.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_http_catalog_setup.HttpCatalogSetupTests.test_public_choose_authorize_discover_select_and_save_survives_metadata_only_restart
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_discovery_commands tests.integration.agents.function_tools.test_http_catalog_setup
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_catalog_discovery tests.integration.agents.function_tools.test_http_presets tests.integration.extensions.mcp_gateway.test_http_catalog_grants
.venv/bin/python -B -m unittest tests.integration.extensions.catalogs.test_http_catalog_setup
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_discovery_commands.CatalogDiscoveryCommandTests.test_in_progress_retry_and_conflicting_or_stale_intents_never_dispatch_again
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The first five commands passed 1, 4, 1, 7 and 33 tests in 10.792, 14.966,
17.400, 51.674 and 102.060 seconds. The first architecture run found the new
HTTP setup test exceeded the direct-child budget of its initial Agent-tools
package (one failure among five checks, 26.823 seconds). That new module was
moved to the existing extension-catalog package, without a budget exception.
Its two tests passed at the corrected path in 31.716 seconds; the final HTTP
admission case passed in 11.347 seconds and all five architecture checks passed
in 26.095 seconds. Existing browser-binding OpenAPI duplicate-operation-ID
warnings remain unrelated to this slice. The earlier command paths above
record actual executed evidence; the extension-catalog path is current.

The complete real HTTP scenario chooses a gateway, authorizes and discovers,
saves remote and typed Profile bindings, rejects a foreign connection selector,
and reads the saved Profile after replacement while correctly refusing lost
catalog custody. Discovery records 8,651 tests in 919 modules. Changed-file
Ruff, formatting and diff checks pass. Logs are disposable
`/private/tmp/branespace-mcp-discovery-*.log`.

Source inventory/CRUD, Run controls, Shell/CLI setup, retained roles, typed
preparation, bearer custody, OAuth and the complete disposable rehearsal remain
required. No installed home, saved key, live account, paid model, dependent pin
or release qualification was used.

### Public Source Inventory And Custom-Source Commands — 2026-09-07

R&D mode. Authenticated HTTP now lists and inspects plugin-declared sources and
canonical custom-source intent, and creates, replaces, disables and deletes
custom sources. The bounded inventory merges declared metadata with paged
canonical source identities. Every selected custom projection is verified in a
SQLite read snapshot; a missing projection produces an unavailable response
rather than silently removing its canonical source from the inventory.
Lifecycle state is presented without claiming execution readiness.

The new closed public commands accept a connection ID, public name, declared
endpoint field, none/static-bearer authentication class, expected source revision
where applicable, and command key. Core derives package coordinates and the
current connection-declaration digest. Requests cannot supply source identity,
raw source content, digests, endpoint values or credentials. OAuth creation
still requires the separate reviewed selector path and is not admitted here.
Source management selects no gateway, grants no authority and performs no DNS.

The existing source event/brane/relation mutation and bounded command completion
share one transaction. Repeated creation returns the same source's current
metadata, including after deletion or provider loss. Stale updates, key reuse
with another intent, and updates to disabled/deleted sources reject. Transaction
and savepoint uncertainty remains explicitly unknown; a repeated unresolved key
cannot create another source. The earlier complete-content and terminal-state
source contract is unchanged; no migration or kernel abstraction was added.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.extensions.catalogs.test_remote_source_commands.RemoteSourceCommandTests.test_create_update_disable_delete_and_duplicate_create_keep_one_canonical_source
.venv/bin/python -B -m unittest tests.integration.extensions.catalogs.test_remote_source_commands
.venv/bin/python -B -m unittest tests.integration.extensions.catalogs.test_remote_source_commands.RemoteSourceCommandTests.test_event_failure_rolls_back_source_and_key_before_explicit_retry
.venv/bin/python -B -m unittest tests.integration.extensions.catalogs.test_http_remote_sources.RemoteSourceHttpTests.test_http_lifecycle_derives_metadata_and_repeated_create_keeps_deleted_intent
.venv/bin/python -B -m unittest tests.integration.extensions.catalogs.test_http_remote_sources tests.integration.extensions.catalogs.test_remote_source_commands tests.integration.extensions.mcp_gateway.test_custom_sources
.venv/bin/python -B -m unittest tests.integration.extensions.catalogs.test_http_catalog_setup.HttpCatalogSetupTests.test_custom_source_http_setup_saves_exact_remote_and_typed_profile_bindings
.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_http_client_selection tests.integration.extensions.mcp_gateway.test_http_catalog_grants tests.integration.agents.function_tools.test_http_presets.FunctionToolHttpShutdownTests
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The first lifecycle case passed in 9.665 seconds. The initial five-command
regression exposed one unclassified injected persistence error in 10.042
seconds; the public boundary now fixes unexpected diagnostics and preserves
the dedicated conflict/unknown types. Its corrected rollback case passed in
10.253 seconds. The first HTTP lifecycle passed in 9.841 seconds; the complete
source regression passed 20 tests in 31.016 seconds, including the interrupted
transaction and canonical inventory corruption/rebuild cases. The real custom
HTTP setup passed in 16.652 seconds through gateway selection, catalog grant,
discovery, remote-plus-typed Profile save and restart inspection. Ten existing
HTTP/lifecycle checks passed in 22.802 seconds; five architecture checks passed
in 24.126 seconds. Changed-file Ruff, formatting and diff checks pass.

Discovery records 8,662 tests in 921 modules. Logs are disposable
`/private/tmp/branespace-mcp-source-*.log`. Detailed readiness/dependency views,
Shell/CLI setup, public Run controls, retained roles, typed preparation, bearer
custody, OAuth and the complete disposable rehearsal remain required. No saved
key, live model, installed home, dependent repin or release qualification was used.

### Read-Only Latest Discovery Recovery — 2026-09-07

R&D mode. The authenticated catalog-operation collection now supports a bounded
read of the latest canonical reservation for an exact source and connection.
The lookup validates the selected operation's complete history and projection,
including an interrupted dispatch prefix. It neither dispatches discovery nor
needs a command key or live observation owner. After process replacement it
returns the durable operation with catalog availability correctly false.

Focused commands:

```text
.venv/bin/python -B -m unittest tests.integration.extensions.catalogs.test_http_catalog_setup tests.integration.extensions.mcp_gateway.test_discovery_commands.CatalogDiscoveryCommandTests.test_in_progress_retry_and_conflicting_or_stale_intents_never_dispatch_again
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
```

The first four-test run exposed a missing DAL validator import (three failures,
53.636 seconds). After correction all four pass in 56.163 seconds, covering
plugin/custom HTTP setup, authority admission, foreign connection isolation,
in-flight inspection and recovery without the original operation ID. All five
architecture checks pass in 26.400 seconds; changed-file Ruff, formatting and
diff checks pass. Existing test identities are unchanged. Logs are disposable
`/private/tmp/branespace-mcp-catalog-latest-*.log`. This is focused conformance,
not release qualification; the remaining implementation scope above is unchanged.

### Shell MCP Source And Catalog Setup — 2026-09-07

R&D mode. Settings / Connections now includes source inventory, custom-source
creation and editing, permanent disable/delete confirmation, explicit connection
and gateway selection, Core-derived catalog access review, authorization and
revocation, discovery, and read-only recovery of the latest operation. Paging
does not discard a newly saved source outside the visible page. Saved source
lifecycle is distinguished from availability; no gateway or tool is selected
because it happens to be the only option.

The fixed trusted Shell facade exposes the existing closed Core routes through
bounded response parsers, exact source/connection and opaque-selector joins,
safe integer checks and explicit command keys. It retains no generic transport
or caller-selected endpoint, provider risk or credential header. Malformed or
lost mutation responses remain unknown. A user may inspect state and explicitly
retry the same captured request; the bridge performs no automatic retries.
Selection and review expiry disable actions. Late results from a replaced
connection, authority or component cannot update the new context.

The source editor uses declared connection metadata. It can onboard a simple
endpoint connection through the existing connection API and vault flow before
submitting closed source intent; connection uncertainty stops that sequence.
The user must refresh and explicitly select a saved connection before continuing.
An uncertain source command retains its exact key and can be retried even after
declaration loss, without repeating onboarding. Credentials do not enter source
commands or results. OAuth creation and bearer catalog use remain unavailable
pending their respective custody/authorization implementation.

The shared refresh icon now has two concrete consumers; its extraction brings
`SystemSurface.tsx` to 999 lines and removes its former 1,005-line exception.
No dependency, kernel contract, migration or durable object type was added.
Existing locked frontend dependencies were copied into the isolated worktree;
the original dependency tree and lockfile were not modified.

Focused commands ran from `shell/web` using the installed Node 24.16.0 binary
(shown as `node` below), with the architecture command from the repository root:

```text
node node_modules/typescript/bin/tsc --noEmit
node node_modules/vitest/vitest.mjs run --environment jsdom src/bridge/remoteToolClient.test.ts src/bridge/trustedShellSession.test.ts src/bridge/stableShellAuthority.test.ts src/host/PermissionPromptabilityPanel.interaction.test.tsx
node node_modules/vitest/vitest.mjs run --environment jsdom src/host/SystemRemoteToolsPanel.interaction.test.tsx src/host/SystemConnectionsPanel.interaction.test.tsx src/host/SystemSurface.interaction.test.tsx
node node_modules/vitest/vitest.mjs run --environment jsdom src/bridge/remoteToolClient.test.ts src/bridge/trustedShellSession.test.ts src/bridge/stableShellAuthority.test.ts src/host/SystemRemoteToolsPanel.interaction.test.tsx src/host/SystemConnectionsPanel.interaction.test.tsx src/host/SystemSurface.interaction.test.tsx src/host/PermissionPromptabilityPanel.interaction.test.tsx src/styles/system-theme-contract.test.ts
node node_modules/vite/bin/vite.js build --outDir /private/tmp/branespace-mcp-shell-ui-build
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_production_sources_do_not_import_repository_test_support tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_sequential_execution_preparation_uses_exact_provenance_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli
git diff --check
```

The first bridge run passed 53 tests in 1.10 seconds. Initial typechecking found
a literal-union inference issue, a required facade fixture update, and later two
test-fixture typing issues; these were corrected without changing the language
target. The first UI run passed 52 of 53 tests in 2.83 seconds: its remaining
test clicked Retry while a read was still pending. Waiting for the actual enabled
control fixed the test; all 53 passed in 2.39 seconds. Final typechecking passes,
117 selected tests pass in 2.48 seconds, and the disposable frontend build passes
in 1.62 seconds with the existing large-chunk warning. All five architecture
checks pass in 25.593 seconds. Python discovery remains 8,662 tests / 921 modules.

A cached Playwright CLI drove the actual trusted Shell operations against a
disposable Core HTTP instance and loopback MCP fault server: create custom source
from a saved connection, choose gateway, inspect exact destination/risk, authorize,
reinspect the active grant, discover, then refresh saved state. The MCP request
counter was zero before discovery, one afterward, and still one after refresh.
Desktop/editor and 390-pixel layout captures were inspected. The fixture's only
console error was its missing favicon. Automatic review initially classified its
synthetic destination as external; read-only running-process and patched-transport
evidence confirmed loopback-only execution, after which the same grant action
was approved. The browser and both fixture servers were stopped, temporary homes
cleaned up, and transient HTML/TSX removed from the worktree. Evidence and logs
are disposable `output/playwright/.playwright-cli/` and
`/private/tmp/branespace-mcp-shell-*`; no saved key, live service or paid model
was used. Final copy/grid adjustments and source-page recovery pass the final
typecheck, interaction, architecture and disposable build checks above.

This is focused conformance, not release qualification. Run Profile tool UI,
detailed dependency/readiness views, CLI setup and public Run controls, retained
roles, typed preparation, bearer custody, OAuth and the complete disposable
integrated rehearsal remain required.

### Function-profile composition choices — 2026-09-07

Implemented the read-only
`GET /api/v1/agent-run-sequential-function-tool-composition-options` query for
an explicitly selected text or contextual function-tool execution profile.
It offers exact mounted Agent worker facets, model options with the matching
declared model-tools contract, and current computer references with stable
selection identities and truthful trust/containment metadata. It compares the
mounted provider evidence with fresh activation/source evidence under a live
operation scope. No provider, tool, default, grant, or Run is selected. Complete
composition and permission admission remain separate from this editor query.
Legacy composition projection identities and default behavior remain exact.

Focused R&D evidence:

- `.venv/bin/python -B -m unittest
  tests.integration.extensions.catalogs.test_function_profile_choices`:
  3 passed in 30.822 s. The initial attempt had one incorrect fixture
  expectation: an unstaged source edit does not replace the mounted immutable
  artifact. The corrected test checks that distinction, then changes the
  declared manifest identity and closes the host to prove stale choices are
  not reused. It also checks authority before query/runtime input, closed
  queries, exact text/contextual selection, no DNS, no computer execution, and
  unchanged durable events.
- The five focused architecture checks used in the prior slice plus
  `tests.integration.agents.runs.test_sequential_agent_composition_options.SequentialAgentCompositionOptionsTests.test_projection_is_exact_safe_non_authorizing_and_candidate_scoped`:
  6 passed in 47.724 s. Log:
  `/private/tmp/branespace-function-choices-architecture.log`.
- Discovery-only inventory: 8,665 test IDs across 922 modules. The new module
  is explicitly assigned to the integration tier. No exhaustive suite,
  dependent repository repin, installed-home mutation, live provider call, or
  release qualification was performed.

The Shell profile dialog and remaining execution/approval/OAuth work continue
in R&D; this query alone is not a completed user workflow.

### Function-tool Profile editor — 2026-09-08

The Shell Run Profile inventory now includes the opt-in Agent-with-tools
family, with separate fixed trusted-facade operations and closed response
validation. Creation requires explicit text/contextual input support, Agent,
compatible model and computer choices. Catalog inclusion is a separate explicit
choice over existing source/connection discovery; it neither discovers nor
grants access. A fresh bounded options snapshot permits an explicitly empty
set or up to 32 ordered typed/MCP tools. Replacement sends the whole profile
under its revision fence; saved stale bindings stay visible until the user
removes and reselects them. Existing Memory and native-role selections survive
replacement. Legacy routes and family defaults remain separate.

The public display projection now carries the already-frozen provider,
projection and remote-tool identities. Fresh remote options additionally carry
the exact admitted catalog operation and connection, so same-named tools and
multiple connections cannot collapse into one selection. Saved intent projects
neither live origin field; the frozen durable binding schema is unchanged.
The Shell verifies catalog origin against the explicitly included source and
connection. It renders descriptions as untrusted text, shows effect/risk/egress,
and requires review after expiry or selection changes. Lost save replies remain
unknown with explicit readback and no automatic retry. Closing is blocked during
save. Late inventory reads are fenced after save/delete so they cannot hide a
new row or restore a deleted one. The inventory remains truthful that Run
execution is not yet publicly available for this family.

Focused R&D evidence:

- `node node_modules/typescript/bin/tsc --noEmit`: passed.
- `node node_modules/vitest/vitest.mjs run --environment jsdom` over
  `src/bridge/functionToolClient.test.ts`, `src/bridge/trustedShellSession.test.ts`,
  `src/bridge/stableShellAuthority.test.ts`,
  `src/host/FunctionToolProfileEditor.interaction.test.tsx`,
  `src/host/FunctionToolProfilesPanel.interaction.test.tsx`,
  `src/host/SystemSurface.interaction.test.tsx`,
  `src/host/PermissionPromptabilityPanel.interaction.test.tsx`, and
  `src/styles/system-theme-contract.test.ts`: 111 passed in 2.05 s.
  An initial stale help-text expectation was updated for explicit per-Run
  selection. The inventory race was reproduced before its fix; the focused
  regression now proves both late-save and late-delete readback behavior.
- `.venv/bin/python -B -m unittest
  tests.integration.extensions.catalogs.test_http_catalog_setup`: all three
  cases passed in the combined initial invocation. That invocation also had a
  mistaken fourth test class name. The corrected lifecycle test then exposed
  its old exact response-key expectation, which now includes the five explicit
  display fields. The final exact lifecycle test
  `tests.integration.agents.function_tools.test_http_presets.FunctionToolHttpLifecycleTests.test_catalog_create_replace_and_delete_through_real_endpoint`
  plus the same five focused architecture checks as the preceding slice:
  6 passed in 34.925 s. The catalog cases verify exact origins, distinct typed
  projection identities, mixed ordered saves and durable metadata-only restart.
- Ruff checks/format and `git diff --check`: passed. A disposable Vite build
  succeeds with the existing large-chunk advisory. No package dependency,
  lock, architecture exception or Python test inventory changed.

A real browser exercised the actual System Profiles panel, trusted facade and
Core HTTP endpoints using a disposable home, exact mounted fixture Agent/model,
and an MCP transport pinned to a local test server. It explicitly chose the
second of two same-named typed definitions and a remote tool, saved, refreshed,
and inspected the ordered bindings. Independent authenticated readback confirms
`read_document_second`; MCP request count remained one (initial discovery), and
no computer action ran. Desktop and 390-pixel Details captures were inspected.
The only browser console error was the fixture's missing favicon. One independent
read omitted the synthetic fixture bearer and was refused; the authenticated
read succeeded without replaying any command. Both servers and the isolated
browser were stopped, temporary homes cleaned, and fixture HTML/TSX/images
preserved outside the worktree at
`/private/tmp/branespace-function-profiles-browser-artifacts`. Logs and failure
evidence are `/private/tmp/branespace-function-profiles-*`.

This is focused conformance, not release qualification. Detailed dependency and
permission readiness, public Run controls, retained roles, typed preparation,
bearer custody, OAuth and the complete disposable integrated rehearsal remain
required. No saved API key, live service, installed home or paid model was used.

### Shared MCP leaf-permission dependencies — 2026-09-08

Saved function-tool Profile Details now explicitly reads which active saved
profiles require the same exact MCP leaf permission. The query compares the
whole registered critical-risk key and Agent caller, reconstructing the
historical MCP scope from frozen selections without opening a catalog,
preparing a Run or granting anything. The prepared authority owner can inspect
its captured leaf requirement, including after the profile becomes stale;
expired and foreign requirements remain refused. The public saved-profile
query fences its source revision and scans candidates in one read snapshot.
Pages bound profiles examined, advance even over no matches, and identify their
coverage as active saved function-tool profiles. Running work and direct callers
may also depend on that permission; this is not a grant-status or readiness claim.

The fixed authenticated HTTP route is
`GET /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/tool-leaf-dependents`
with required `expected_revision` and `tool_binding_id`, bounded `limit`, and
optional `after_preset_id`. It rejects bodies, unknown/duplicate queries,
noncanonical page sizes, stale revisions, unknown bindings and typed selections.
The trusted Shell facade validates the closed response and exact request echo;
the Details component cancels stale reads and renders names as plain text. No
kernel contract, durable event, schema migration or dependency was introduced.

Focused R&D evidence:

- The exact shared-revocation and stale-catalog preparation regressions passed
  (2 tests, 43.265 s). Two initial fixture failures were preserved: direct
  one-off discovery needed its actual `local.cli` origin, and a negative
  candidate needed the production ordinal rematerializer to keep its definition
  digest valid. Neither fix relaxed a production boundary.
- `tests.integration.extensions.catalogs.test_http_catalog_setup.HttpCatalogSetupTests.test_custom_source_http_setup_saves_exact_remote_and_typed_profile_bindings`,
  plus `FunctionToolHttpGuardTests.test_authority_precedes_body_query_identity_and_endpoint_work`
  and `test_queries_bodies_and_idempotency_are_explicit` from
  `tests.integration.agents.function_tools.test_http_presets`: 3 passed in
  17.293 s. These include durable metadata-only restart, no event writes and
  exact matching across two profiles.
- The shared-revocation regression plus the repository architecture policy and
  the same four app-service boundary checks as the preceding slice: 6 passed
  in 50.512 s.
- `node node_modules/typescript/bin/tsc --noEmit`: passed after correcting an
  initial UI alert prop name. Vitest over `src/bridge/functionToolClient.test.ts`,
  `src/host/FunctionToolProfilesPanel.interaction.test.tsx` and
  `src/bridge/trustedShellSession.test.ts`: 21 passed in 1.32 s. The final added
  expiry assertion was verified by rerunning the latter file: 9 passed in 501 ms.
- Ruff/format, `git diff --check`, and a disposable Vite build passed (862 ms;
  existing large-chunk advisory). Python test inventory remains unchanged.

A real headed browser exercised the actual Settings Details component, trusted
facade and Core endpoint with two saved fixture profiles sharing one Echo MCP
leaf. Both names appeared at desktop and 390-pixel width. Independent fixture
readback retained two profiles, one initial MCP discovery request and no
computer invocation. Only the missing fixture favicon produced a console error.
The browser and loopback servers were stopped. Fixture artifacts and logs remain
under `/private/tmp/branespace-function-tool-dependencies-*`; no user home,
saved key, installed daemon or live external service was used. A sandboxed CLI
inspection disrupted the first browser socket; the isolated browser was reopened
with the required local process permission and its orphaned daemon was stopped.

This remains focused R&D conformance. Complete grant readiness and Run controls,
retained roles, typed authority preparation, bearer custody, OAuth and the full
disposable integrated rehearsal are still required; release qualification has
not been run.

### Live role preparation and public grant review — 2026-09-08

The application now prepares the saved function-tool Profile and its exact
current computer resource through one managed context for CLI or Web callers.
Computer policy limits are explicit; no fallback presenter or resource is
selected. Preparation creates no challenge, grant, turn, Run or tool invocation.
Fresh challenge tokens do not change an otherwise identical binding or grant;
a changed computer policy produces a different complete v3 context-egress
scope. Web preparation requires the host-owned presenter, and binding
currentness now also checks that presenter's live successor chain. Expiry or
revocation blocks subsequent grant writes. Closing or failed preparation
withdraws exactly its own resource custody.

A bounded application owner retains up to sixteen immutable grant reviews on
one thread, admits one request at a time, expires idle reviews without another
request, and releases all preparation during shutdown before catalog/runtime
teardown. The production HTTP composition passes the existing live Shell
presenter registry and the same remote catalog used by Profile setup. Three
fixed routes now expose review, atomic authorize-all and individual revoke;
they accept only saved-profile/review/requirement selectors and revision fences.
The closed response verifies model/context and Agent-use/MCP leaf pairs, exact
caller, critical MCP risk and shared-revocation semantics. Grant commands remain
idempotent, do no network work and create no operation approval.

For this first HTTP review lane, GET requires `expected_revision`,
`computer_allowance` (1..16), `delegation_lifetime_seconds` (1..3600), and the
existing `Branespace-Presenter-Session-Id` header. The host fixes one computer
predicate with per-operation approval and returns those reviewed limits,
current resource identity, display label and binding digest. This supplies the
complete policy-dependent context scope instead of silently guessing a Run's
computer policy. Mutations require the exact configured Origin and current
presenter; GET permits the ordinary absent Origin header while still resolving
the exact presenter against the configured Origin. No caller supplies a scope,
risk, destination, provider or authority digest. The existing fixed-Memory and
native-role grants remain separate, and typed leaf scope preparation is still
unavailable in this initial review owner.

Focused R&D evidence:

- Three exact role-preparation scenarios initially ran in 73.221 s. CLI grant
  reuse/policy changes and failed-setup cleanup passed; the Web fixture rejected
  a test clock that was not an exact UTC whole second. After correcting that
  fixture, the Web expiry/grant-write test passed in 26.000 s.
- The host-owned grant review scenario passed in 33.464 s, including review,
  authorize, duplicate command readback, individual revoke and resource cleanup.
- The actual HTTP adapter/routes with disposable mounted Profile, model and MCP
  catalog passed review, atomic grant, replay and revoke, plus authority-before-
  parsing checks: 2 tests in 33.538 s. Tests reject foreign selectors, injected
  risk, unknown/duplicate parameters, noncanonical or out-of-bounds limits and
  GET bodies. Model and computer invocation counts remain zero.
- The final idle-expiry owner regression, both HTTP shutdown cases, existing
  Profile create/replace/delete lifecycle, repository policy and the same four
  focused app-service boundary checks as the preceding slice passed: 9 tests
  in 69.131 s. Shutdown composition proves the grant owner shares the actual
  server presenter registry and catalog. The small loaded-plugin-id projection
  moved unchanged into the existing plugin-runtime HTTP composition module,
  retaining its prior main-module export; no file-size exception was added.
- Ruff and formatting pass. Discovery only (no exhaustive execution) records
  8,670 tests in the same 922 modules. Temporary evidence is
  `/private/tmp/branespace-function-tool-run-role-*.log`,
  `/private/tmp/branespace-function-tool-hosted-grant-review.log`, and
  `/private/tmp/branespace-function-tool-grants-*.log`.

This is focused backend conformance. Shell permission controls are next, along
with full Run controls, typed and retained-role preparation, bearer custody,
OAuth and the complete disposable integrated rehearsal. No saved API key, live
external service, installed home, release artifact or qualification gate was
used.

### Shell grant review, authorization and revocation — 2026-09-08

Profile details now expose the captured grant review through three fixed trusted
operations. The client validates the closed response, complete model/context
and Agent-use/MCP pairs, critical MCP risk, presenter, Profile revision and
requested computer policy. Mutation bodies contain only captured selectors,
revision fences and an idempotency key. Presenter and bearer custody remain in
the existing trusted session. No raw scope, risk, provider or destination is
accepted from the panel.

The panel shows destinations, effects, data transfer, current grant states and
the exact shared revocation scope. Review limits are explicit (initially 16
computer actions and 1800 seconds, one initial goal and per-operation approval).
Changing choices, policy or authority invalidates pending/captured reads. A
review expires after at most sixty seconds; commands also check expiry when a
suspended page has not fired its timer. A pending mutation locks the details
dialog. An uncertain command remains visible and requires an explicit current
read before another action; it is never automatically retried. Successful
commands also require a fresh review before further changes.

The disposable browser exercised the actual HTTP grant owner and actual
ephemeral presenter registry: four missing grants became active after one
explicit authorization; revoking the MCP leaf left the other three active;
another saved Profile read that same leaf as revoked. Those operations caused
no additional MCP request or computer invocation. Desktop and 390px layouts
were inspected; the narrow dialog's scroll and client widths were both 368px.

The extended browser exercise encountered the existing five-minute catalog
custody boundary. Expired observations fail review; a new observation alone
does not substitute for the one saved in the Profile. The explicit recovery
path was then exercised: discover a fresh catalog, include it in the Profile
editor, remove the stale selection, select the current definition, and save
under the revision fence. Grant review then succeeded. The new binding required
new model/context/Agent-use grants while the exact MCP leaf remained revoked.
Improving this renewal experience remains part of the broader Run/setup work.
The exercise also exposed and fixed saved Agent/model/computer options appearing
blank after asynchronous choice loading, with a focused regression test.

Focused R&D evidence:

- TypeScript validation passes. The grant client, panel, Profile interactions
  and trusted-session expiry checks pass: 27 tests in four files, 1.76 s.
- The Shell build passes; it retains the existing large-chunk advisory.
- Repository architecture policy passes. A twenty-test Shell/repository check
  recorded eight failures. Repeating the nineteen Shell checks against the
  immutable preceding commit `60a82d73549db312da6bed53a7d65118a9eb344d` reproduced
  the same eight failures: legacy lexical/header inventories and presentation
  bans have drifted from previously implemented surfaces. These broad checks
  are not reported as passing. The old prompt/control scan now admits only the
  exact selector-bound revoke label, accessible label and callback in this
  panel; generic permission controls remain subject to that scan. The same
  guard is also exercised separately on the five new grant-owned source files.
- Ruff, formatting and diff checks pass. No backend behavior, migration, ADR
  decision, dependency or test inventory changed in this slice.
- Temporary evidence uses `/private/tmp/branespace-function-tool-shell-grants-*`
  and `/private/tmp/branespace-function-tool-grants-browser-*`. Browser driver
  failures are retained: an unbounded response-body wait was stopped, and the
  later renewal check used ordinary UI actions. Final fixture evidence records
  three loopback catalog requests (initial plus two explicit refreshes), two
  Profiles and zero computer invocations. Fixture browser/server processes were
  stopped; screenshots and fixture entrypoints were moved outside the checkout.

This completes the bounded Shell grant-management lane, not function-tool Run
activation or release qualification. Full Run controls, other role dependencies,
typed and retained-role authority, catalog renewal integration, bearer custody,
OAuth, legacy architecture-check alignment and the complete disposable workflow
remain. No saved API key, live external service or installed home was used.

### Web initial-consent preparation — 2026-09-08

R&D; this is a preparation slice, not Web Run activation or qualification.
The new Web entrypoint uses the actual retained computer presenter custody to
bind the existing function-tool challenge packet and plan to `local.http` and
the live presenter session. The CLI and Web entrypoints reject custody prepared
for the other surface. Currentness includes the exact presenter identity and
its registry lifetime; retiring it invalidates preparation. The existing CLI
initial-Run owner rejects Web packets before constructing an owner.

The actual mounted-role regression checks packet/request correlations, no
events or effects during preparation, cross-surface refusal and presenter
retirement. Focused unittest evidence:

- `tests.integration.agents.function_tool_preparation.test_initial_consent.`
  `FunctionToolInitialConsentTests.test_web_packet_binds_actual_presenter_and_cannot_cross_the_cli_surface`
  together with the existing packet-persistence check: **2 passed, 25.204 s**.
- Web preparation together with the existing controlling-terminal consumption
  scenario: **2 passed, 50.641 s**. Logs are retained under
  `/private/tmp/branespace-function-tool-web-initial-{preparation,cli-isolation}.log`.
- `.venv/bin/python -B -m unittest` selecting application package layout,
  application surface-import boundaries and repository architecture policy:
  **2 passed, 1 failed, 12.540 s**. The layout inventory omits the already
  tracked `branespace/app/services/memory/management` directory; this slice
  adds no modules. The failure is preserved in
  `/private/tmp/branespace-function-tool-web-initial-architecture.log`.
- Ruff check passed for changed Python sources; discovery-only test inventory
  is **8,671 tests / 922 modules**. No product suite ran for inventory refresh.

Canonical Web turn submission, signed initial-decision consumption, execution
and operation-approval routing remain the next implementation work. No model
or external-service call, shared runtime restart, repin or release gate ran.

### Canonical Web turns and signed initial consumption — 2026-09-08

R&D. Web function-tool submission now accepts and claims the exact prepared
Profile on its owning thread, with the actual presenter retained in canonical
turn facts and command idempotency. Presenter/current-role checks run before
acceptance and again after the claim within the same transaction. The Web
context builder reads only the accepted text and canonical history after both
exact model/context grants, seals the real workspace, and refuses a foreign,
retired or CLI presenter before content materialization. The existing turn/Run
binding correlates origin and presenter with the actual consent plan.

The initial owner now admits a separate Web entrypoint. It shares the existing
Web proof verification and bounded challenge CAS with the legacy owner, then
uses the existing atomic initialization and strict consumed readback. Wrong
packets, decisions and MACs cannot reach the CAS; a corrected proof can still
decide that pending challenge. Denial creates no Run. Any unexpected exception
after entering the decision CAS is conservatively unknown, closes custody and
cannot retry. A consumed Web launch is refused by the CLI worker entrypoint.
There is no new durable schema, migration, consent state or kernel abstraction.

Focused evidence, using `.venv/bin/python -B -m unittest` with exact test
selectors (no live account or external service):

- The three new Web methods in
  `tests.integration.agents.function_tool_preparation.test_submission.FunctionToolSubmissionTests`:
  **3 passed, 126.075 s**, including both preacceptance and postclaim rollback.
- `tests.integration.agents.function_tool_preparation.test_initial_owner.FunctionToolWebInitialOwnerTests.test_exact_signed_web_decision_consumes_once_and_never_enters_the_cli_worker`:
  **1 passed, 56.481 s**. Two preceding failures were in adversarial test-packet
  construction (immutable mapping, then the wrong constructor); both logs were
  preserved before using the actual immutable packet type.
- The other three new Web initial-owner tests plus the existing CLI
  `test_terminal_consent_transfers_exact_custody_once_with_consumed_expiry`,
  submission `test_saved_profile_is_atomically_accepted_claimed_and_prepared_without_queue_race`,
  and legacy Web `test_web_proof_applies_only_exact_cas_and_replay_is_inert` /
  `test_web_approval_uncertainty_fences_retry_and_start`:
  **7 passed, 229.075 s**.
- `tests.architecture.capabilities.test_accepted_agent_tools_adrs`,
  `tests.architecture.repository.test_repository_architecture_policy` and
  application `test_app_services_do_not_import_surfaces_server_or_cli`:
  **22 passed, 13.769 s**. This is not a whole-repository architecture pass;
  previously recorded Shell/layout inventory failures remain outstanding.
- Ruff check/format and `git diff --check` passed. Discovery-only inventory is
  **8,678 tests / 922 modules**.

Logs remain in `/private/tmp/branespace-function-tool-web-turn-preparation.log`,
`/private/tmp/branespace-function-tool-web-initial-consumption-packet-fixture.log`,
`/private/tmp/branespace-function-tool-web-initial-regressions.log` and
`/private/tmp/branespace-function-tool-web-run-architecture.log`.
The actual Web scenario ends with one bound, running, zero-Move Run; worker
launch, operation-presentation delivery and normal Shell submission are next.
No shared daemon, saved credential, plugin pin or release artifact changed.

### Web worker and exact tool-operation presentation — 2026-09-08

R&D. A consumed Web launch now uses the same worker, function-tool callbacks,
Move journal, termination and canonical conversation-publication owners as
the CLI path. The entrypoints require their exact consent origin. Before the
first managed model request, Core resolves the actual Web presenter's live
chain and issues a distinct Job-only tool-decision session bounded by the Run
deadline. The trusted application host receives that session and the existing
bounded `FunctionToolOperationPresenter` for authenticated delivery; its
notification cannot approve an operation. Exact signed tool proofs still
gate each MCP invocation. Every cleanup path retires the child session.

The mounted-runtime scenario performs public application turn submission,
canonical context, signed initial approval, one real worker's model proposal,
a signed decision from a separate synthetic browser thread, one loopback MCP
call, final model response, terminal closure and canonical conversation
publication. The initial presenter and tool presenter use different keys. The
tool key appears in neither recorded model requests nor durable events, and
host transcript custody is cleared after closure.

Focused commands and results:

- `.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_coordinator.FunctionToolWebCoordinatorTests.test_web_consent_worker_tool_approval_and_mcp_publish_one_canonical_turn`:
  **1 passed, 84.183 s**; three completed Moves and one canonical output.
- The three other `FunctionToolWebCoordinatorTests` methods, existing CLI
  `FunctionToolCoordinatorTests.test_consumed_turn_runs_three_real_moves_and_releases_output_after_closure`
  and `test_submission.FunctionToolPublicRunTests.test_public_session_submission_completes_a_real_model_tool_model_turn`:
  **5 passed, 346.997 s**. Denial makes no MCP call; an uncertain MCP result
  preserves the running prefix and stops model continuation; failed presenter
  delivery retires its key with zero model requests/Moves and makes no false
  terminal claim about the initialized Run.
- `.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli`:
  **2 passed, 12.246 s**. Ruff and whitespace checks passed. Discovery-only
  inventory is **8,682 tests / 922 modules**.

Logs: `/private/tmp/branespace-function-tool-web-worker-first.log`,
`/private/tmp/branespace-function-tool-web-worker-regressions.log` and
`/private/tmp/branespace-function-tool-web-worker-architecture.log`.
This is application/worker conformance evidence with disposable providers,
not a normal-browser workflow or release qualification. Hosted turn control,
HTTP routes, Shell submission/approvals and the remaining full-plan scope
continue next. No live account, shared daemon or release artifact changed.

### R&D checkpoint — hosted Web turns and public presenter metadata, 2026-09-08

The application now hosts each accepted function-tool turn on one owning
thread, keeping initial consent and worker launch custody on that thread.
HTTP threads exchange bounded snapshots and exact signed decisions. The
composition retains at most sixteen turn owners, uses canonical submission
idempotency after eviction, and closes Run owners before catalog and runtime
custody during shutdown. The ordinary server composes seven dedicated routes
for submission, initial consent, public tool-session metadata, retirement and
per-operation consent. Admission checks precede input parsing; no generic tool
invoker or Boolean approval endpoint is exposed.

Before UI wiring, review caught a flaw in draft key delivery: bearer authority
could retrieve the child signing key. The bounded ADR-159 clarification and its
exact companion now require derivation from the private parent key. HTTP carries
only public Job/session metadata. Registry and HTTP worker tests independently
derive the child key, reject altered metadata, prove exact signed consumption,
and verify that model requests and durable events contain no signing key.

A shutdown fault at the initialized-worker handoff reproduced a transient
unknown result with a still-running canonical turn. The host now settles an
unpublished turn conservatively, preserving the Run and any proven Move tail.
Long-poll observers wait for that settlement instead of spinning on the stopped
host. The regression proves a canonical unknown turn with its zero-Move Run,
no model call and no computer effect. No external-effect replay is introduced.

Focused verification (all disposable R&D):

- `.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_operation_presenter.JobToolOperationPresenterTests tests.integration.agents.function_tool_preparation.test_web_controls.FunctionToolWebHttpWorkerTests`:
  **11 passed, 183.336 s**. The actual HTTP path completes one worker's
  model/tool/model flow with exact initial and operation consent.
- `.venv/bin/python -B -m unittest tests.integration.agents.function_tool_preparation.test_submission.FunctionToolHostedWebTurnTests.test_shutdown_at_worker_handoff_preserves_an_unknown_zero_move_run tests.integration.agents.function_tool_preparation.test_submission.FunctionToolHostedWebTurnTests.test_signed_denial_finishes_canonical_turn_without_a_run_or_effect tests.integration.agents.function_tool_preparation.test_web_controls.FunctionToolWebHttpBoundaryTests tests.integration.agents.function_tool_preparation.test_web_controls.FunctionToolWebShutdownTests`:
  **5 passed, 105.277 s**, after the shutdown correction.
- `.venv/bin/python -B -m unittest tests.architecture.http.test_surface_hygiene tests.architecture.http.test_route_guard_patterns`:
  **22 passed, 3.182 s**. The explicit inventory now includes the earlier MCP
  source and Profile grant routes plus these seven routes. Both route scanners
  distinguish ordinary dictionary reads from dynamic registration while
  retaining rejection of unknown decorators and nonliteral registered paths.
- `.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.application.test_service_and_cli_layout_boundaries.ArchitectureBoundaryTests.test_app_services_do_not_import_surfaces_server_or_cli`:
  **23 passed, 13.506 s**. Discovery-only inventory: **8,694 tests / 923 modules**.

Ruff and whitespace checks pass. Earlier focused tests also exercised pending
turn cancellation, owner close before initial approval and a lost initial CAS
acknowledgement. Failure evidence remains in
`/private/tmp/branespace-function-tool-web-shutdown-handoff-first.log` and
`/private/tmp/branespace-function-tool-web-shutdown-handoff-settled.log`;
the passing logs are `branespace-function-tool-web-http-derived-key.log`,
`branespace-function-tool-web-shutdown-and-boundaries.log`,
`branespace-function-tool-web-route-inventory.log` and
`branespace-function-tool-web-hosted-final-architecture.log` in `/private/tmp`.

This checkpoint is backend conformance evidence. Conversation UI integration,
the full ordinary-browser workflow, typed integrations, retained native
callbacks, CLI wiring, credential custody and OAuth remain in the authorized
implementation scope. No paid model call, live account, shared daemon,
dependent-repository repin or release qualification ran.

### R&D checkpoint — private Shell consent and conversation selection, 2026-09-08

The existing conversation composer now offers the opt-in function-tool Profile
family without changing legacy defaults. The saved model is fixed. Read-only
permission inspection binds the saved revision and visible computer allowance
and Run lifetime; stale, incomplete or mismatched reviews disable submission.
Listing saved intent reports indeterminate readiness, and the actual Run still
checks authority independently. The System grant panel and composer share the
same exact-selection check. Rapid limit changes coalesce behind the current
read instead of overlapping the Core review owner.

The trusted Shell owns initial challenge packets, operation nonces and derived
non-extractable Job keys. A conversation receives only complete Core-authored
renderings, fingerprints, expiry and fixed decision controls. Foreign views,
changed parent/generation, malformed descriptors, altered rendering and expired
reviews cannot dispatch. Decisions are sent once; an uncertain response never
reactivates its approval button. Terminalization and disposal clear local key
references. Local forgetting alone does not claim acknowledged Core revocation.

The ordinary conversation renderer, private bridge, actual Core HTTP schemas,
worker and MCP gateway completed a disposable browser Run with two model calls,
one MCP call, three Moves, one successful receipt and zero unsuccessful
attempts. The initial and operation approvals were separate clicks; Core
accepted the derived child-key proof. The model was a deterministic fixture,
and the gateway's live socket target was independently observed as loopback.
This fixture substitutes parent bootstrap and does not qualify production
browser registration or a live external MCP service.

The browser exposed and corrected hidden-panel CSS precedence and overlapping
limit-review requests. An earlier completed fixture turn had a no-effect
`binding_drifted` receipt after its catalog observation expired; this is not a
successful tool invocation. Another approval expired while automatic approval
review checked the fixture's displayed external destination. After read-only
inspection proved that the mounted gateway used the test connector and its
actual socket was `127.0.0.1`, review accepted the same local-only test action.
No external transmission or approval bypass was used.

Focused checks:

- Node 24.16.0: `node_modules/typescript/bin/tsc --noEmit` passed.
- `node_modules/vitest/vitest.mjs run --environment jsdom src/bridge/agenticClient.test.ts src/bridge/trustedShellSession.test.ts src/bridge/functionToolRunClient.test.ts src/presenter/presenterProof.test.ts src/presenter/functionToolProof.test.ts src/host/FunctionToolGrantPanel.interaction.test.tsx src/modules/agentic/module.interaction.test.ts src/modules/agentic/functionToolControls.test.ts src/modules/agentic/functionToolProfiles.test.ts`:
  **168 passed, 7.27 s**, including the existing conversation scenarios, exact
  HMAC checks, foreign-view rejection, lost receipts, active-view focus, expiry
  and coalesced permission reads. An initial test reproduced premature abortion
  of an in-flight decision on an uncertain status snapshot; the fix preserves
  that request until its receipt or canonical settlement.
- `node_modules/vite/bin/vite.js build` passed, with the existing large-chunk
  advisory. No release artifact was published or repinned.
- `.venv/bin/python -B -m unittest tests.integration.agents.function_tools.test_http_presets.FunctionToolHttpLifecycleTests.test_catalog_create_replace_and_delete_through_real_endpoint`:
  **1 passed, 10.389 s** for the readiness projection and saved lifecycle.
- `.venv/bin/python -B -m unittest tests.architecture.shell.test_invocation_boundaries.ArchitectureBoundaryTests.test_web_shell_authority_handoff_is_memory_only tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.repository.test_repository_architecture_policy`:
  **23 passed** after updating the four existing oversized-file records with
  exact counts and the bounded composition rationale. The Shell guard now also
  checks private function-tool custody and the conversation facade's exclusions.

Evidence is under `/private/tmp`: `branespace-function-tool-conversation-final-*`,
`branespace-function-tool-browser-success-run-inspection.json`,
`branespace-function-tool-browser-third-counts.log`, and
`branespace-function-tool-browser-loopback-proof.log`. The known-failure receipt
is in `branespace-function-tool-browser-first-run-inspection.json`; initial UI
failure evidence is in `branespace-function-tool-composer-first.log`. Disposable
screenshots and browser entry sources are in
`branespace-function-tool-browser-artifacts/`. The fixture servers are stopped.

This remains focused R&D. The next conversation gap is displaying canonical
tool receipts, including known failed attempts when the Agent itself completes.
Catalog renewal UX, typed integration authority, retained native callbacks,
ordinary CLI wiring, static credential custody, OAuth, full Shell layout and
bootstrap verification, and the complete integrated rehearsal remain in scope.
No live OpenAI key was read or used. The previously recorded broad Shell
architecture baseline failures and exhaustive/release gates were not rerun.

### R&D checkpoint — durable conversation tool receipts, 2026-09-08

Conversation history now projects the accepted turn's existing execution
profile through the application DTO, HTTP response and Shell parser. The
field remains optional for historical responses and test adapters. Production
reads obtain it directly from the canonical turn, so a refreshed view does
not need the original approval owner or a currently available saved Profile
to recognize function-tool history. This is a surface projection of ADR-159's
existing receipt semantics, not a new architecture decision or durable object.

The private bridge exposes one bounded read-only turn-receipt operation. It
validates exact response fields, turn/session correlation, profile, identities,
settlement timestamps, monotonic page sequences, counts and the orthogonal
completed-with-limitations summary. It rejects raw arguments/results and
invented uncertain settlements. Reads need current Shell authority but never
the original Job presenter or its signing key. A new view can inspect a
historical turn without gaining operation-approval custody.

The conversation renders durable tool labels, settlement, effect certainty,
safe reason and next-action metadata beside the response. A completed response
with known failed attempts remains completed and displays its limitations.
An uncertain outcome retains its own message and has no fabricated terminal
receipt. Paging replaces a bounded 32-item window; at most two reads run at
once and at most 100 displayed turns retain receipt state. Only active views
poll running turns. Failed refreshes identify retained receipts as the last
verified observation. Disposal aborts reads; refresh and paging never invoke
or retry a tool. Disclosure and focus survive transcript rerendering.

Background permission refresh now preserves the user's disclosure state.
Explicit Profile/limit selection and manual refresh can still open details
when permissions need attention. Existing large-file exceptions were reviewed
and adjusted only for the canonical metadata plumbing, receipt composition and
focus preservation; all receipt transport and rendering logic is separate.

Verification:

- TypeScript `tsc --noEmit` passed. The final eight-file Vitest selection
  passed **165 tests in 7.45 seconds**, covering the existing Agentic and
  trusted-session clients, consent ownership, strict receipts, old conversation
  flows, paging, uncertainty, focus, stale reads and quiet refresh. Logs:
  `/private/tmp/branespace-function-tool-receipts-final-types.log` and
  `/private/tmp/branespace-function-tool-receipts-final-tests.log`.
- The real HTTP worker scenario passed **1 test in 89.083 seconds**, then
  retired its entire transient presenter registry and reread the canonical
  completed turn plus successful content-free receipt through HTTP. The legacy
  create/submit/list/reload path passed **1 test in 10.026 seconds**. Logs:
  `/private/tmp/branespace-function-tool-receipts-http.log` and
  `/private/tmp/branespace-function-tool-receipts-legacy-http.log`.
- The memory-only Shell boundary, Accepted Agent-tools ADR checks and repository
  architecture policy passed **23 tests in 13.059 seconds**. The production
  Vite build passed in **869 ms**, retaining its existing large-chunk advisory.
  Logs: `/private/tmp/branespace-function-tool-receipts-architecture.log` and
  `/private/tmp/branespace-function-tool-receipts-build.log`. Ruff and whitespace
  checks passed. No exhaustive suite or qualification gate ran.
- An actual browser used the ordinary Agentic renderer/private bridge, the
  production workspace geometry/theme, real Core routes and a deterministic
  disposable model/MCP fixture. Two explicit approvals produced **2 model
  calls, 1 loopback MCP call, no computer calls and 1 successful receipt**.
  Reload retained the receipt and response, with no approval modal and no
  additional effect. Evidence is in
  `/private/tmp/branespace-function-tool-receipts-browser-evidence.json`; the
  inspected screenshots, fixture files and console log are in
  `/private/tmp/branespace-function-tool-receipts-browser-artifacts/`.
  This fixture still bootstraps a synthetic parent key; normal installed Shell
  bootstrap and the full integrated workflow remain separate gates. Its
  optional spatial endpoint is absent, and the retired tool-approval observer
  returns unavailable after completion; neither changes durable receipts.
- Automatic approval review initially rejected the broad initial Run warning.
  Read-only inspection verified the exact staged fixture worker and log-only
  cancelled computer handler, then the retry was accepted. The first browser
  attempt had already ended before any model/tool effect while that review was
  resolved; its evidence was preserved. The fresh successful rehearsal used
  the same verified fixture behavior and an actual loopback-only MCP connector.
  No rejected action was bypassed, and no approval remains blocked.

Both disposable servers and the dedicated browser session were stopped. No
saved API credential, live home, shared daemon, dependency lock or release
artifact changed. The remaining scope still includes explicit child-presenter
retirement UX, typed role authority and first concrete tool, retained native
roles, ordinary CLI orchestration, catalog renewal, static-bearer custody and
reflection fences, OAuth lifecycle, remaining legacy guard alignment, and the
complete disposable integrated rehearsal.

### R&D checkpoint — explicit tool-presenter retirement, 2026-09-08

The conversation's tool review now offers **Stop approving tools**. The private
bridge resolves the owned child from its retained Core descriptor, fences
subsequent approvals immediately, clears its private review/key references and
sends one bodyless DELETE to the existing exact-child retirement route. A
foreign view cannot retire the owner, and a late asynchronous approval signature
cannot dispatch after the local fence. A later initial-status read cannot
restore tool readiness or mint another child. Clearing a view still only clears
local custody; retirement is an explicit action.

The UI distinguishes a confirmed Core retirement from an unavailable or
uncertain acknowledgement. It never claims Run cancellation, rollback or
absence of already dispatched effects. It does not automatically retry a lost
DELETE, recover the old presenter or reenable its approvals. The operator can
return to the conversation and inspect canonical receipts. Inactive views
cannot submit retirement or take focus. Hidden controls remain hidden under
the product's button styles.

Focused verification:

- The initial real HTTP retirement test passed **1 test in 77.420 seconds**.
  A foreign child was rejected without retiring the live one; exact retirement
  rejected the prepared signature and repeated metadata delivery. The parent
  remained usable, two deterministic model calls completed the turn, and no
  MCP call dispatched.
- After adding exact receipt assertions and extracting the shared worker
  scenario, the retirement and preserved approval-success HTTP branches passed
  **2 tests in 165.826 seconds**. Retirement records a known unsuccessful,
  no-effect proposal with `presenter_unavailable` and no tool Move. Log:
  `/private/tmp/branespace-function-tool-retirement-http-final.log`.
- The existing/new bridge, consent controls and conversation interaction tests
  passed **120 tests in 7.16 seconds**. An additional asynchronous-signature
  fence test was then added; the two affected bridge/control files passed
  **15 tests in 1.17 seconds**. Logs:
  `/private/tmp/branespace-function-tool-retirement-first.log` and
  `/private/tmp/branespace-function-tool-retirement-fence.log`.
- TypeScript, the production Vite build, Ruff and whitespace checks passed.
  The existing build chunk-size advisory remains. The selected Shell authority,
  Accepted ADR and repository policy checks passed **23 tests in 12.940 seconds**.
  Logs use `/private/tmp/branespace-function-tool-retirement-{types-final,build,architecture}.log`.
  Inventory discovery is now **8,695 tests in 923 modules**; it is not a full
  test-suite execution. No browser retirement ceremony or release-qualification
  gate ran in this slice; the preceding receipt/reload browser rehearsal remains
  the latest browser evidence.

This exposes existing Accepted retirement semantics and adds no new authority,
durable state or retry path. The remaining full-plan work is unchanged apart
from completion of the explicit child-retirement control.

### R&D checkpoint — static MCP response custody, 2026-09-08

The new private application-owned `McpBearerResponseCustody` binds one static
credential read, one raw-response handle and one normalized-response admission
to exact operation/source/recipient/dispatch commitments. The exact vault read
is deferred until the owning context proves acknowledged dispatch and current
authority. Wrong requirement, repeated access, cross-thread use, stale parent,
foreign handle, duplicate response or failed invalidation closes custody.
The helper clears its private comparison bytes and callbacks after admission
or failure. It grants no source, invocation, credential or result authority.

The staged gateway now retains the bounded observed raw bytes even if HTTP
headers or MCP parsing fail. Such failures still submit those bytes to the
host reflection check once; a safe raw admission never converts a rejected
catalog or uncertain invocation into success. This closes a path that formerly
skipped scanning malformed responses. No request is replayed. The host also
rejects a reflecting normalized provider result after safe raw admission.

ADR-160's bounded clarification and its exact companion freeze the existing
guard-policy digest preimage and static-MCP host-only admission commitment;
ADR-159 and the register carry reciprocal clarification. No public MCP package,
OAuth credential fence, durable authority, or independently numbered ADR was
added. The host helper uses application composition and the existing pure
kernel guard, with no new kernel service or vault abstraction.

Verification, all in R&D:

- `.venv/bin/python -B -m unittest tests.unit.app.services.secrets.test_mcp_bearer_response tests.contract.tools.test_credential_response_policy tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound`
  passed **45 tests in 12.560 seconds**. Log:
  `/private/tmp/branespace-static-mcp-custody-architecture-final.log`.
- `.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_bearer_custody tests.integration.extensions.mcp_gateway.test_gateway tests.integration.extensions.mcp_gateway.test_transport`
  passed **28 tests in 29.670 seconds**. Log:
  `/private/tmp/branespace-static-mcp-custody-gateway-verified.log`.
  The real staged gateway used only synthetic vault values and a disposable
  loopback transport seam. Cases include paged catalog discovery, exact bearer
  headers, raw header/description/wrapper reflection, normalized substitution,
  malformed JSON, duplicate HTTP headers, and unauthorized responses.
- Initial failure evidence remains in
  `/private/tmp/branespace-static-mcp-custody-{fast,gateway-final}.log`:
  ADR-159 exceeded its line budget after clarification, and seven existing
  malformed-catalog subcases expected raw scanning to be skipped. The ADR was
  condensed within its existing limit and the assertions now require exactly
  one raw check while preserving failed/no-catalog outcomes.
- Ruff check/format and `git diff --check` passed for the changed source and
  tests. Test discovery records **8,710 tests in 925 modules**. No exhaustive
  suite, Shell rebuild, live model call, or release-qualification gate ran.

Production authenticated-source eligibility remains closed. Durable recipient
acceptance/invalidation, exact production vault/context wiring, catalog and
Profile grants, and result/settlement joins are the next required slice. These
tests do not establish production credential custody or a complete integrated
rehearsal. The user's saved OpenAI credential remains untouched.

### R&D checkpoint — durable static MCP recipient acceptance, 2026-09-08

The static-MCP recipient acceptance is now a closed, deterministic kernel
metadata record and an event-backed brane in the existing SQLite substrate.
Its accepted/invalidated state and exact revisions commit source, independently
selected gateway, connection snapshot, endpoint projection, guard and trusted
rendering. The decision proof is downstream of the record digest; its accepted
event names the exact canonical catalog-grant event that commits the record.
This prevents a circular grant/proof/acceptance preimage. The pure kernel state
machine exists because canonical trust metadata and replay are host rules;
vault access, actual proof verification and source/provider selection remain
application composition, with concrete effects in plugins.

The metadata store requires an active exact catalog grant before accepting,
checks canonical connection and grant ancestry, and commits its event, brane
and typed connection-event relation transactionally. Invalidation is an exact
CAS with a content-free diagnostic. It can share a transaction with catalog
rejection; either both commit or both roll back. Repeating the exact already
invalidated state writes nothing. A stale response cannot invalidate a later
explicit repair. Replay and projection rebuild reconstruct metadata only.

Static-bearer catalog reservation, dispatch, observation and reuse now require
the exact current acceptance and matching source/client/connection/guard joins.
Invalidation quarantines an already observed catalog without erasing its
canonical history. Regranting an old scope cannot restore recipient readiness;
a fresh accepted revision changes the dependent scope commitments. OAuth
cannot use this static-only metadata or fence.

ADR-159's bounded clarification freezes the record, accepted/invalidation
events, proof and causal-grant joins in its sole companion. ADR-160 and the
register carry reciprocal metadata. No new numbered ADR, projection table,
migration, runtime context or generic kernel service was introduced.

Verification:

- `.venv/bin/python -B -m unittest tests.contract.tools.test_recipient_acceptance tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.repository.test_repository_architecture_policy tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound`
  passed **35 tests in 12.594 seconds**; log:
  `/private/tmp/branespace-static-mcp-recipient-architecture-final.log`.
  The six contract tests were rerun after tightening invalid-predecessor input
  diagnostics; `/private/tmp/branespace-static-mcp-recipient-contract-final.log`.
- `.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_recipient_acceptance tests.integration.extensions.mcp_gateway.test_catalog_operations`
  passed **22 tests in 25.118 seconds**. Log:
  `/private/tmp/branespace-static-mcp-recipient-persistence-final.log`.
- `.venv/bin/python -B -m unittest tests.integration.extensions.mcp_gateway.test_catalog_authority.RemoteCatalogAuthorityTests.test_bearer_source_cannot_gain_grant_without_recipient_acceptance_or_resolve_a_secret`
  passed **1 test in 9.745 seconds**, confirming that public authenticated-source
  eligibility is still closed without the actual ceremony. Log:
  `/private/tmp/branespace-static-mcp-recipient-public-gate-final.log`.
- Ruff and whitespace checks passed. Test discovery records **8,728 tests in
  927 modules**. Initial fixture errors are preserved in the `persistence-first`,
  `persistence-second` and `focused` logs under the same `/private/tmp` prefix:
  an attempted update correctly hit the append-only event trigger, a fixture
  used the wrong dispatch property, and another supplied an unwrapped catalog
  dictionary. Corrected fixtures retain append-only enforcement and strict
  production value types. No exhaustive or release gate ran.

This checkpoint proves durable metadata and catalog currentness, not the full
authenticated source workflow. Actual trusted-presenter proof verification,
HTTP/Shell/CLI ceremony, exact vault/context composition, Profile bindings and
tool result settlement remain required before production bearer eligibility.
All credentials and presenter/provider coordinates here were synthetic;
the user's saved OpenAI key, installed home and shared daemon were untouched.

### R&D checkpoint — exact signed static-MCP recipient review (2026-09-08)

The normal catalog setup composition now issues a bounded recipient disclosure
for a saved static-Bearer source/client/connection. Inspection reads metadata
only. The private Shell presenter signs the exact displayed review under a
separate HMAC domain, binding the host generation, root session, request and
rendering commitments, expiry and one-use requirement nonce. An ordinary HTTP
command bearer cannot accept a recipient. Core consumes the nonce before the
bounded atomic catalog-grant/recipient-acceptance transaction; callback failure
does not restore it. An exact current acceptance can be reused, while reflection
or binding drift requires a new acceptance revision and new grant scope.

The Shell shows the confidentiality limitation, exact escaped recipient review
and fingerprint, and requires an explicit “Trust recipient and allow catalog
access” action. Its private bridge rejects copied/changed/expired reviews and
late signatures after presenter invalidation. After an uncertain response,
an explicit retry with the original live presenter retains only the identical signed command and idempotency key;
it never signs again or automatically retries. Core's duplicate path returns
metadata without restoring invalidated acceptance. No key or signer enters the
public operation facade. The existing unsigned unauthenticated setup remains
available. ADR-159's sole companion records the exact proof and rendering
mechanics; reciprocal ADR-160/register metadata remains aligned.

Focused verification:

- `.venv/bin/python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_recipient_review
  tests.integration.extensions.mcp_gateway.test_http_catalog_grants` — 11 passed,
  25.287 seconds. These include actual HTTP routing/composition, valid signed
  acceptance, bare-bearer refusal, forged MAC/target/Origin/generation, stale
  connection and review, atomic rollback, nonce consumption after failure,
  durable reflection fencing, explicit fresh repair, and duplicate inspection.
- `.venv/bin/python -B -m unittest
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
  tests.architecture.repository.test_repository_architecture_policy.RepositoryArchitecturePolicyTests.test_repository_satisfies_architecture_policy`
  — 25 passed, 12.788 seconds. Five focused ADR structural checks plus the
  no-presenter authenticated-source eligibility regression passed (6 tests,
  10.018 seconds).
- `node node_modules/vitest/vitest.mjs run --environment jsdom
  src/bridge/staticMcpRecipientClient.test.ts src/bridge/remoteToolClient.test.ts
  src/host/SystemRemoteToolsPanel.interaction.test.tsx` — 30 passed; focused Shell review,
  private-key and existing setup checks, including the original signed-command
  retry. The canonical rendering test uses a digest produced by Core and checks
  the browser MAC against an independent HMAC implementation. A malformed
  acknowledgement permits exact-command inspection while the presenter remains
  live; transport loss retires it and prevents any retained-command resend.
- `node node_modules/typescript/bin/tsc --noEmit`, Vite build, changed-Python
  Ruff checks/format and `git diff --check` passed. Vite retained its existing
  large-chunk advisory. Test inventory is 8,736 tests / 928 modules.

Evidence is in `/private/tmp/branespace-static-recipient-review-*`. Initial
failures preserved a fixture's omitted update arguments and a browser fixture
using ordinary JSON newline escaping instead of Core canonical JSON; both were
corrected and their exact scenarios rerun. This checkpoint performs no vault
read or MCP request and uses only disposable connection references and presenter
keys. Production bearer release, joined raw/normalized admission, authenticated
catalog discovery and invocation, OAuth, typed tools, remaining callbacks and
the complete disposable integrated workflow remain unfinished. No real API key,
installed-home mutation, release artifact, repin or qualification was performed.

### R&D checkpoint — authenticated static MCP catalogs (2026-09-08)

An explicitly accepted static source now uses its exact bound vault reference
only after the canonical catalog dispatch marker is committed and acknowledged.
The private one-call context revalidates the current source, client, connection,
grant and recipient acceptance around credential access and response admission.
All catalog pages share one bounded raw response and one credential release.
Core independently scans the normalized catalog and commits the joined response
admission digest with the catalog observation before exposing definitions.

Reflection atomically invalidates the exact acceptance and rejects that catalog.
Transaction or post-commit readback loss closes live custody and returns an
unavailable/unknown result without a separate fallback rejection or response.
The exact accepted predecessor or committed pair remains inspectable. Fresh
signed recipient review, regrant and explicit discovery can produce a new
catalog; old custody and command replay cannot repair acceptance. The raw wire
budget remains 1 MiB; the normalized scan uses the existing catalog contract's
larger enclosing-JSON budget.

Focused verification:

- `.venv/bin/python -B -m unittest
  tests.integration.extensions.mcp_gateway.test_static_catalog
  tests.integration.extensions.mcp_gateway.test_catalog_discovery
  tests.unit.app.services.secrets.test_mcp_bearer_response` — 34 passed,
  51.255 seconds. This covers two-page discovery, exact lazy vault access,
  raw and normalizer-injected reflection, secret-free durable facts, stale
  recipient refusal, fresh repair, revoked grants, lost marker acknowledgement,
  atomic rollback and lost invalidation readback.
- Test inventory now contains 8,744 tests in 929 modules. The exact 17-child
  connection and gateway-test package budgets record their separate custody
  and fault-injection ownership; no package limit is widened generally.
- `tests.architecture.capabilities.test_accepted_agent_tools_adrs` — 24 passed.
  `tests.architecture.repository.test_repository_architecture_policy` — 1 passed,
  11.737 seconds, after recording those two exact package budgets. Changed-file
  Ruff check/format and `git diff --check` passed.

Evidence is in `/private/tmp/branespace-static-catalog-*`. Early failures
identified a fixture using the HTTP entry point without its canonical command
key and a currentness callback returning a record where the private custody
contract requires no value. Both were corrected and the exact scenarios passed.
Tests use a disposable staged gateway, synthetic recipient and vault, and
loopback routing in place of public DNS/TLS. No real credential or installed
home was used. Authenticated Profile selection/invocation, OAuth, typed tools,
remaining callbacks and the complete disposable workflow are still unfinished.
This is focused R&D evidence, not release qualification.

### R&D checkpoint — authenticated MCP conversation tools (2026-09-08)

Saved Profiles, exact grant review, per-operation consent and the hosted worker
now admit static-Bearer MCP bindings. Credential custody remains private to one
acknowledged dispatch, reads only the exact connection reference, and checks
current authority around access. The gateway's bounded raw response and Core's
normalized response must both pass admission before any result is staged. The
same admission digest joins the durable settlement and model-visible result.
Recipient and Profile reviews disclose the exact credential destination, model
disclosure, prompt-injection risk and the finite scans' confidentiality limits.

Raw or normalized reflection fences the exact recipient and preserves an
uncertain dispatched tool without releasing a result or retrying. Failed
invalidation or readback closes custody. A reproduced race showed that a
recipient could be invalidated after result staging but before settlement;
settlement now rechecks currentness inside its write transaction. A late
revocation cannot produce a known successful receipt or model result.

Focused verification:

- `tests.integration.agents.function_tools.test_static_remote_execution` was
  exercised in focused groups: the first two success/reflection cases passed
  in 67.072 seconds; eight custody/fault cases passed in 245.108 seconds; the
  additional invalidation-readback and exact host-review cases passed in
  59.098 seconds. No whole-suite result is claimed for those overlapping runs.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_static_remote_execution.StaticRemoteToolExecutionTests.test_recipient_invalidation_after_result_staging_blocks_the_settlement_transaction
  tests.integration.agents.function_tools.test_invocation_journal` — 20 passed,
  216.679 seconds, after preserving the initial failing race evidence.
- `.venv/bin/python -B -m unittest
  tests.integration.agents.function_tools.test_static_remote_execution.StaticHostedToolConversationTests`
  — 1 passed, 108.238 seconds, through the actual HTTP endpoints, private signed
  approvals, hosted worker, model/tool/model callbacks and canonical receipt.
- The unauthenticated remote-execution module plus the exact hosted grant-review
  ownership test passed: 10 tests, 213.412 seconds. The three affected Shell
  bridge/permission/Profile interaction files passed: 20 tests, 1.48 seconds.
  TypeScript and Vite build passed. Changed-file Ruff check/format, 24 Accepted
  ADR checks, the repository architecture guard and `git diff --check` passed.
- Test inventory is 8,755 tests in 930 modules. Only the measured connection
  custody and function-tool test package budgets changed.

The disposable Chrome rehearsal selected the static Profile, submitted a normal
conversation, approved the initial Run and exact tool request, and displayed
the completed response with `Echo · succeeded`. Reload retained the same
receipt and response, with two model requests, one MCP request, two vault reads
(catalog plus invocation) and no computer execution. The receipt contains a
response-admission digest. The fixture used synthetic root bootstrap, model and
vault, and a verified loopback socket; installed bootstrap and external TLS/MCP
were not exercised. Earlier browser attempts preserved expired-catalog and
uncertain dispatch evidence; one exposed a remaining unauthenticated-only
worker gate, which the hosted regression now covers. The completed run's
console recorded a retired approval poll and an unsupported fixture spatial
query as 503s. Its final shutdown-only JSON export rejected a `mappingproxy`;
the completed and reloaded evidence had already been saved through HTTP.

Evidence and browser artifacts are under
`/private/tmp/branespace-static-tool-*`. No real key, installed home, source
plugin pin, release artifact or remote repository was changed. Catalog renewal
and Profile rebind UX, OAuth, typed tools, remaining callbacks, ordinary CLI
submission and the complete installed disposable workflow remain unfinished.
This is focused R&D evidence, not release qualification.

### R&D checkpoint — catalog renewal inside Profile editing (2026-09-08)

The Profile editor now reuses the existing MCP setup owner for its explicitly
selected source and connection. Users can inspect access and discover a fresh
catalog without leaving the owning dialog. Including a newer observation is a
separate explicit action. The old selected tool definitions remain visible but
unavailable until removed and replaced with explicitly reviewed current choices.
No discovery, tool selection, Profile save or permission grant is automatic.

Discovery reports busy state to the Profile dialog, blocks conflicting edits
and cancellation, and invalidates captured tool options before its mutation.
The embedded setup cannot choose a different connection. Authority loss aborts
its request and discards late results without including or saving them.

`node node_modules/vitest/vitest.mjs run --environment jsdom
src/host/FunctionToolProfileEditor.interaction.test.tsx
src/host/SystemRemoteToolsPanel.interaction.test.tsx
src/host/FunctionToolProfilesPanel.interaction.test.tsx` passed 29 tests in
2.19 seconds. The renewal test first reproduced the missing in-dialog action;
the authority-loss test also verified exact connection selection and no late
Profile write. TypeScript, Vite build and `git diff --check` passed. Evidence
is under `/private/tmp/branespace-catalog-renewal-*`. This is focused component
R&D, not an installed bootstrap or live-provider rehearsal. OAuth and the
other remaining full-workflow items in the preceding checkpoint remain open.

### R&D checkpoint — OAuth public contracts and metadata custody (2026-09-08)

This is a bounded implementation checkpoint, not an implemented Connect flow or
release evidence. The two Accepted public API leaves now contain the four exact
metadata-only effect packages and request/response validators, the strict URI
and bounded JSON rules, the standard public metadata projection, and the first
private metadata context/transport/result-sink interfaces. Candidate arrays
retain every original member and order, reject canonical duplicates, and cannot
be filtered or replaced by a normalizer. Raw unknown metadata extensions never
cross the secretless projection. This does not establish issuer compatibility,
an explicitly selected adapter, registration, approval, or authorization.

The new source catalog plugin `ai.branespace.core.connections` publishes all four
frozen packages and implements only the metadata provider so far. Browser,
exchange and refresh handlers and the refresh caller requirement remain unwired.
The staged metadata handler was loaded through ordinary runtime discovery over
disposable canonical activation fixtures, then exercised with host custody and
fixture dispatch/read participants. The host independently parses the bounded
transport observation, admits exactly one matching private result, and checks
its public commitment before release. Private wrappers reject copying and
serialization, and revoke after consumption or handler return. Concurrent or
repeated attempts, lost dispatch acknowledgement, malformed input, invented
metadata, currentness loss and expiry release no admitted observation or retry.
These tests do not exercise public DNS/TLS/HTTP, a real approval/operation
journal, registration, browser launch, callback, credential custody or refresh.

ADR-160's existing canonical-replay rule is clarified to carry the complete
closed metadata record, alongside its independently checked digest, in each
introducing event. The companion also fixes the implemented standard metadata
projection and well-known candidate mechanics. Neither clarification grants
effects, persists private protocol material, or changes lifecycle transitions.
The exact application-service child count changes from 30 to 31 for dedicated
external-authorization custody, with no general architecture-budget increase.

Verification:

```text
.venv/bin/python -B -m unittest tests.contract.authorization.test_oauth_contracts tests.contract.authorization.test_oauth_metadata tests.integration.extensions.authorization.test_metadata_provider tests.contract.tools.test_generic_exclusions tests.architecture.capabilities.test_accepted_agent_tools_adrs
55 tests passed in 10.305s

.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
1 test passed in 13.036s
```

Ruff check/format and `git diff --check` pass for the changed source. Inventory
contains 8,782 tests in 933 modules; this is discovery, not an exhaustive run.
Initial fixture failures (wrong manifest `requires` shape and noncanonical
temporary activation paths) are preserved under
`/private/tmp/branespace-oauth-metadata-*.log`; canonical fixture paths load the
actual staged handler. No installed-home changes, dependency repins, live API
calls or release qualification were performed. Registration, its canonical
journal, both approval phases, the real strict transport, and the remaining
OAuth/tool/CLI/native callback workflow are still required.

### R&D checkpoint — canonical OAuth registration journal (2026-09-08)

Closed client-registration declarations and records now enforce exact origins,
issuer/resource/callback grammar, client-auth methods and scope ceilings. A
protocol-neutral kernel transition enforces one current record per stable slot,
exact predecessor replacement and monotone revisions after retirement. The
SQLite adapter commits the full canonical publication, registration brane,
custom-source relation and rebuildable current pointer in one writer scope.
Reads verify the projection against history; rebuilding emits no events and
does not re-authorize or revive a record. Lost commit acknowledgement remains
unknown until canonical inspection proves what committed.

The publication boundary requires a trusted origin/currentness participant.
These tests supply that participant and source admission as fixtures. There is
no working registration command, activation ceremony or OAuth Connect flow in
this checkpoint. The next slice must join current source/type/profile facts
and the controlling terminal before accepting operator registration. Published
metadata alone is not authorization eligibility.

ADR-160 and its exact companion clarify the closed field encodings, stable slot
preimages and separate slot/subject revisions. The SQLite package budget is
measured at 30 children for the dedicated authorization adapter; other budgets
are unchanged.

Verification:

```text
.venv/bin/python -B -m unittest tests.contract.authorization.test_client_registrations tests.contract.authorization.test_registration_events tests.unit.kernel.domain.authorization.test_registration_slots tests.integration.extensions.authorization.test_registration_journal tests.integration.extensions.authorization.test_metadata_provider tests.architecture.capabilities.test_accepted_agent_tools_adrs
64 tests passed in 19.927s

.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
1 test passed in 11.774s
```

Ruff check/format and `git diff --check` passed. Test discovery records 8,808
tests in 937 modules; the full suite was not run. Logs and the computed inventory
are under `/private/tmp/branespace-oauth-registration-*`. No real network,
browser authorization, credential read/write, installed-home migration or
release qualification was performed.

### R&D checkpoint — activated standard authorization profile (2026-09-08)

The fixed connection steward now stages the sole accepted inert OAuth profile
through ordinary runtime registration. Publication independently checks its
owner, manifest, artifact and all four frozen packages; failed contributions
publish no profile. Current-snapshot lookup also requires the exact loaded owner
and activation coordinates. The imported profile value grants no authority, and
the caller must retain a live runtime fence and revalidate canonical activation
when using the snapshot. Source setup and client registration are not yet wired
to that lookup in this checkpoint.

The companion freezes the nine existing profile choices and their digest.
Runtime profile publication has its own module, increasing the measured runtime
package budget from 27 to 28. No kernel vocabulary or lifecycle state changes.

The focused command below passed its 50 contract, staged-runtime and Accepted
ADR tests. Its repository check initially failed because the registration module
had reached 1,001 lines. Compacting an existing unchanged field declaration
brought it below the limit; the separate repository check then passed in
11.816 seconds. The original failure remains in the focused log.

```text
.venv/bin/python -B -m unittest tests.contract.authorization.test_oauth_contracts tests.contract.authorization.test_profile_publication tests.integration.extensions.authorization.test_metadata_provider tests.architecture.capabilities.test_accepted_agent_tools_adrs tests.architecture.repository.test_repository_architecture_policy
.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
```

Evidence is under `/private/tmp/branespace-oauth-profile-*`. Inventory now has
8,814 tests in 938 modules; discovery is not a full-suite run. No network,
browser authorization, vault, installed-home or release workflow ran.

### R&D checkpoint — OAuth source setup and trusted CLI registration (2026-09-08)

The shared custom-source command service now accepts OAuth setup under the exact
mounted standard profile plus canonical current activation. The MCP integration
adds a public-client OAuth connection type. Source creation persists its own
independent profile/source/connection commitments and grants no tool or OAuth
authority. An unchanged mounted snapshot cannot override canonical steward
deactivation. The existing none/static source behavior remains covered.

`agent-tools remote-sources` now exposes list/create/update/disable/delete
through that service. `connections oauth-client-registrations register` accepts
only bounded public fields and a named secret requirement, derives the fixed
Core callback from its configured port, and reviews the complete immutable
registration, exact source/connection revision and catalog predecessor on the
verified controlling terminal. Publication rechecks both clocks and all captured
parents under the runtime fence and SQLite writer before the atomic slot CAS.
Denial, stale parents or a competing publication append no registration. Lost
post-commit readback reports the registration id with an unknown outcome and
performs no retry. `show` inspects the canonical historical record.

The native disposable CLI rehearsal displayed and consumed its exact phrase
through `/dev/tty`, committed one registration event, returned the same public
record, and removed its temporary home. The first attempt correctly failed when
the filesystem sandbox denied the fixed terminal open; the subsequent tool
escalation was approved for this synthetic, DNS-prohibited rehearsal. Evidence
is `/private/tmp/branespace-oauth-registration-tty-result.json` and its named
script. No real credential, remote registration or OAuth authorization was used.

Verification:

```text
.venv/bin/python -B -m unittest tests.integration.extensions.authorization.test_source_setup tests.integration.extensions.authorization.test_registration_journal tests.integration.extensions.catalogs.test_remote_source_commands tests.integration.extensions.authorization.test_metadata_provider tests.contract.authorization.test_client_registrations tests.contract.authorization.test_profile_publication tests.architecture.capabilities.test_accepted_agent_tools_adrs
81 tests passed in 42.144s

.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
1 test passed in 12.910s
```

Ruff check/format and whitespace checks pass. The inventory contains 8,828 tests
in 939 modules; this is discovery, not an exhaustive run. The exact runtime
package budget is 33 and CLI command budget 18 for the focused terminal and
command modules. Logs are under `/private/tmp/branespace-oauth-registration-command-*`.

This checkpoint completes local operator registration, not OAuth Connect.
Plugin-declaration registration activation, explicit registration and adapter
selections, both discovery/browser approvals, actual strict metadata transport,
the callback receiver and credential lifecycle remain required. HTTP/Shell
registration mutation is unavailable; no installed-home or release work ran.

### R&D progress — explicit durable client selection

`connections oauth-client-selections select` now offers the exact compatible
operator registration on the controlling terminal. Its immutable host-issued
snapshot binds the current source, connection, profile, registration, expected
selection slot, nonce and 120-second deadline. Even one option needs its visible
`SELECT` phrase. Selection grants no discovery, browser, token or tool authority.
`show` reads the saved historical choice after restart. The canonical selection
journal atomically replaces or clears an exact predecessor, preserves empty-slot
revisions, and reconstructs branes/relations without a new pointer table. Parent
drift, declined/invalid choice and CAS loss append no selection; uncertain commit
or readback remains inspectable by selection id without automatic retry.

The disposable native-terminal rehearsal passed with one selection event and
no network or credential access. Its synthetic home was removed; evidence is
`/private/tmp/branespace-oauth-selection-tty-result.json` and its named script.

```text
.venv/bin/python -B -m unittest tests.integration.extensions.authorization.test_source_setup tests.integration.extensions.authorization.test_registration_journal tests.integration.extensions.authorization.test_selection_journal tests.integration.extensions.catalogs.test_remote_source_commands tests.integration.extensions.authorization.test_metadata_provider tests.contract.authorization.test_client_registrations tests.contract.authorization.test_registration_selections tests.contract.authorization.test_profile_publication tests.architecture.capabilities.test_accepted_agent_tools_adrs
106 tests passed in 52.720s

.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
1 test passed in 12.189s
```

Ruff and whitespace checks pass. Discovery counts 8,853 tests in 941 modules;
the exhaustive suites were not run. Logs use `/private/tmp/branespace-oauth-selection-*`.
This is focused R&D evidence. Adapter selection, approved metadata discovery,
browser/callback/token lifecycle, plugin-origin registration and the remaining
HTTP/Shell/typed-tool integration still require implementation. No installed
home, provider dependency pin or release artifact was changed.

### R&D progress — activated pure metadata adapter

The MCP connection integration now publishes one exact standard metadata
adapter for its OAuth type. Host publication checks the closed descriptor,
schema/membrane commitments, same-owner connection type and actual synchronous
callable provenance, then retains the normalizer under its artifact import
scope. Descriptor and callable publish atomically; missing, duplicate, stale or
forged contributions cannot become a current option. Cross-plugin coordinates
remain an exact later compatibility join. Host normalization checks all request
parents, complete result equality and currentness before and after the call.
The adapter receives public data only and declares no effect capability.

The companion now distinguishes inert trusted runtime registration from
operation admission. Loading the registered first-party handler gives it no
private operation context, metadata I/O or phase approval. The actual staged
handler rejects a context-free call, and the actual staged adapter normalizes
public metadata without DNS. An initial incorrect local import path was fixed
before real activation; its failure log is retained.

```text
.venv/bin/python -B -m unittest tests.contract.authorization.test_metadata_adapters tests.contract.authorization.test_profile_publication tests.contract.authorization.test_oauth_metadata tests.integration.extensions.authorization.test_metadata_provider tests.integration.extensions.authorization.test_source_setup tests.integration.extensions.catalogs.test_remote_source_commands tests.architecture.capabilities.test_accepted_agent_tools_adrs
83 tests passed in 34.226s

.venv/bin/python -B -m unittest tests.architecture.repository.test_repository_architecture_policy
1 test passed in 13.532s

.venv/bin/python -B -m unittest tests.integration.extensions.authorization.test_metadata_provider.OAuthMetadataProviderTests.test_actual_adapter_preserves_complete_public_metadata_and_has_no_capability tests.architecture.capabilities.test_accepted_agent_tools_adrs
26 tests passed in 10.372s
```

Ruff and whitespace checks pass. Inventory discovery reports 8,860 tests in
942 modules; the exact runtime-package budget is 29. Evidence uses
`/private/tmp/branespace-oauth-adapter-*`. Explicit adapter selection and
approved discovery transport are next; the OAuth callback, credential lifecycle,
typed tools and remaining surfaces are still incomplete. These focused checks
are not exhaustive or release qualification, and used no real credentials,
installed homes, dependency repins or release artifacts.

### R&D progress — terminal OAuth metadata discovery (2026-09-08)

The initial discovery prefix now joins the actual activated source, explicit
client registration selection, resource/endpoint projections and complete
eligible adapter set. A controlling-terminal adapter choice and exact rendered
first approval precede canonical consumption and the two one-use metadata
effects. The registered HIGH-risk provider, kernel policy, exclusive writer,
live parent checks, private result custody and bounded HTTPS transport are
composed in that path. Durable traces precede release of observed public data.
Cancellation reuses the authorization identity on a later attempt; lost
consumption, dispatch or trace acknowledgement retains the existing attempt
without another request or writer takeover.

This is an internal discovery prefix, not a usable public OAuth Connect command.
It retains complete issuer candidates and rejects a missing registered issuer
or absent RFC 9207 support. Complete durable candidate/issuer proofs, the second
approval, browser/callback, token exchange/custody, refresh, recovery and downstream
OAuth tool use remain unfinished. Leaving the current internal context performs
explicit pre-exchange cleanup, retaining the metadata traces. It neither creates
credentials nor declares authorization success.

Focused verification:

```sh
.venv/bin/python -B -m unittest \
  tests.integration.extensions.authorization.test_discovery_attempt \
  tests.integration.extensions.authorization.test_ceremony_journal \
  tests.integration.extensions.authorization.test_metadata_effect_journal \
  tests.contract.authorization.test_resource_bindings

.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_repository_architecture_policy \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
```

These passed 42 tests in 60.843 seconds and 26 checks in 13.109 seconds.
Changed Python files pass Ruff checking and formatting; `git diff --check`
passes. Test inventory discovery records 8,935 tests in 950 modules; that is
an inventory update, not an exhaustive test run.

The disposable real controlling-terminal rehearsal also passed, using the
actual registered provider and sealed HTTP transport with fake TLS sockets:
two explicit terminal decisions, two metadata requests, two successful traces,
zero credential access, zero external network requests, and no held writer
after explicit cleanup. Its local result is
`/private/tmp/branespace-oauth-discovery-tty-result.json`. The ordinary sandbox
denied `/dev/tty`; the approved terminal-access rehearsal passed. This evidence
does not establish a complete OAuth journey or release qualification.

### R&D correction — one discovery clock (2026-09-08)

The two reads now share the existing 60-second discovery deadline from approval
consumption and its original monotonic cutoff. Each effect carries that earlier
deadline. Previously each read could start a fresh window within the 120-second
review lifetime. A clock-rollback regression reproduced the extra second request
against immutable coordinator source from `8ac6530b`; the corrected path refuses
the request and leaves only the first effect in the journal.

`python -B -m unittest tests.integration.extensions.authorization.test_discovery_attempt
tests.integration.extensions.authorization.test_metadata_effect_journal` passed
20 tests in 54.625 seconds. The repository-policy and Accepted ADR checks passed
26 tests in 14.272 seconds. Ruff and diff checks pass. Inventory discovery now
records 8,936 tests in 950 modules. The before/after evidence is retained under
`/private/tmp/branespace-oauth-discovery-budget-*.log`; this remains focused R&D.

### R&D progress — durable issuer candidates (2026-09-08)

The second metadata reservation now introduces the complete closed normalized
protected-resource observation and canonical issuer set. Its scope commits
that record, the resource metadata and exact registration-constrained issuer.
Live admission and canonical replay independently join the successful first
read's invocation, request, trace and private result commitment. Omitting a
candidate, substituting a document and rehashing it, or citing a different
trace cannot authorize the second request. The original public issuer array
is preserved beside the complete sorted canonical set; unknown extensions
and raw response bytes remain outside the journal. The first-read record and
its existing example commitments are unchanged.

The bounded in-place ADR-160 amendment closes the previously underspecified
second-read scope and its reservation variant. No new state machine, table,
migration or effect capability was added. The pure evidence module keeps
dependencies acyclic; its reviewed contract-package allowance increases from
17 to 18 direct children. Missing evidence in an old disposable prototype
second reservation is rejected, never synthesized through repair or retry.

```sh
.venv/bin/python -B -m unittest \
  tests.contract.authorization.test_issuer_candidates \
  tests.contract.authorization.test_metadata_effect_records \
  tests.integration.extensions.authorization.test_metadata_effect_journal \
  tests.integration.extensions.authorization.test_discovery_attempt

.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_repository_architecture_policy \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
```

These passed 35 focused tests in 58.468 seconds and 26 architecture checks in
13.350 seconds. They include the actual registered two-read coordinator,
journal reopen, large complete candidate records, missing evidence, altered
trace ancestry and a substituted private document blocked before another
request. An earlier focused behavior run passed 15 tests in 33.461 seconds.
Evidence is retained under `/private/tmp/branespace-oauth-candidates-*.log`.
Changed Python files pass Ruff and whitespace checks; inventory discovery
records 8,945 tests in 951 modules. No external network, credentials, installed
home or release artifact was used. Issuer-selection proof, second approval,
browser/callback, credential lifecycle and the remaining tool/surface work
remain unfinished; this is focused R&D evidence, not release qualification.

### R&D progress — standard server compatibility (2026-09-08)

Discovery now applies the fixed Authorization Code/S256 profile to the exact
saved client registration and normalized server metadata. Missing PKCE support,
an incompatible grant/response type, absent required issuer-response support,
or an unsupported registered authentication method fails closed. RFC 8414's
defaults are explicit: omitted grant types include authorization code; omitted
authentication methods imply Basic only. An explicit resource bearer-method
list without `header` stops after the first read. Incomplete remote scope
advertisements neither expand nor shrink the local registration's default
request. The companion cites the governing RFC rules and retains both distinct
approvals and unchanged fixed public capability packages.

```sh
.venv/bin/python -B -m unittest \
  tests.contract.authorization.test_issuer_candidates \
  tests.integration.extensions.authorization.test_discovery_attempt

.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_repository_architecture_policy \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
```

These passed 22 tests in 46.024 seconds and 26 architecture checks in 13.245
seconds. The final real-coordinator incompatibility scenario passed separately
in 19.734 seconds after test-only formatting cleanup. It retains successful
read traces, issues no extra request for an incompatible resource, and leaves
authorization absent with no credential operation. Ruff checking/formatting
and whitespace checks pass. Inventory discovery records 8,950 tests in 951
modules. Evidence is `/private/tmp/branespace-oauth-server-profile-*.log`.
This is isolated R&D with fake TLS sockets and no external network or
credentials, not a completed browser/credential ceremony or qualification.

### R&D progress — bounded issuer proof (2026-09-08)

The actual two-read coordinator now derives the complete issuer-selection
proof from its canonical successful second trace, exact candidate record,
registration and independently normalized server document. Substituted server
documents, different trace ancestry and late reissuance fail the parent join.
The proof remains a private proposal until the second approval introduces it
into canonical history; this change does not implement that approval or make
OAuth Connect usable.

The bounded ADR-160 amendment assigns proof expiry to second-approval
consumption. Its issue time is inside the original discovery window; its
admission lifetime is at most 120 seconds and cannot exceed the original
operation deadline. The coordinator retains the original monotonic cutoff.
Historical proof decoding and parent checking do not renew a review window or
read a clock. A future published generation retains immutable lineage under
the existing credential, parent-drift and maintenance-grant rules; an old
admission timestamp is not an automatic reconnect timer. The ADR's earlier
mechanical clarifications were consolidated without changing their rules.

```sh
.venv/bin/python -B -m unittest \
  tests.contract.authorization.test_issuer_candidates \
  tests.integration.extensions.authorization.test_discovery_attempt

.venv/bin/python -B -m unittest \
  tests.contract.authorization.test_issuer_candidates \
  tests.integration.extensions.authorization.test_metadata_effect_journal

.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_repository_architecture_policy \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs
```

These passed 26 tests in 52.705 seconds, 25 tests in 21.741 seconds (including
the final late-reissuance regression), and 26 architecture checks in 12.776
seconds. Ruff checking/formatting and whitespace checks pass. Inventory
discovery records 8,954 tests in 951 modules. Evidence is retained under
`/private/tmp/branespace-oauth-issuer-proof-*.log`. No external network, real
credentials, installed homes or release qualification were involved. The next
slice is the second durable approval and its trusted review; browser/callback,
token custody/refresh/recovery and the remaining tool surfaces still follow.

## Outcome

The smallest complete outcome is an ordinary durable conversation whose saved
profile explicitly binds model-native function tools from both:

1. one typed integration capability; and
2. one user-configured remote MCP server.

The Agent can call either tool through Core-owned authority and Move
lifecycle. A known bad proposal, denied call, stale tool, pre-dispatch outage,
or expired OAuth authorization becomes visible evidence and does not poison the
Agent worker. A possible unconfirmed **tool** effect terminalizes the turn as
`outcome_unknown`; its Job, Run, and in-flight Move remain deliberately
unclosed and inspection classifies the uncertainty from the durable dispatch
fence. A separate uncertain OAuth credential mutation happens before dependent
tool dispatch: it disables that exact tool for the Run with
`authorization_reconciliation_required`, lets unrelated work continue, and may
produce an ordinary known-no-effect limitation receipt. The Web Shell, HTTP
inspection, and CLI all show the same safe durable known-settlement receipts or
derived tool-effect uncertainty classification, while live Agent updates
explain meaningful transitions without exposing hidden reasoning or raw
provider data.

## Owner Review Checkpoints

The jointly accepted decisions resolve these twelve review choices; retain
them here as the implementation checklist:

1. A new Agent profile receives one tightly bounded exception to the current
   generic-invoker prohibition: only a finite, exact, profile-selected set of
   opaque handles may be invoked.
2. Existing `model.infer.v1`, conversation profiles, native image/Web-search
   callbacks, worker ABI, and old Move semantics remain immutable. New behavior
   is available only through additive contracts and profiles.
3. Arbitrary MCP is conservative. Remote schemas and annotations cannot lower
   risk or prove idempotency; ambiguous post-dispatch mutations are
   `outcome_unknown`, even when that is less convenient.
4. One model call returns either assistant output or exactly one tool proposal.
   A multi-proposal response is unsupported and causes no tool dispatch.
5. OAuth reconnection prepares a new turn. The first version does not claim to
   pause and resume the same Run across browser or Core restart.
6. The first MCP transport is remote HTTPS. Local stdio, private-network
   access, parallel calls, MCP sampling/elicitation/resources, and dynamic
   mid-Run additions remain separate work.
7. Persistent grants do not approve model-authored arguments. Arbitrary MCP is
   always `per_operation`: after validation and before tool Move creation, the
   trusted presenter must see a bounded Core rendering of every validated
   model-authored argument and approve the exact sealed request commitment. A
   digest alone is not informed consent. Denial, expiry, independently proven presenter loss, and
   noninteractive use disable only that tool for the Run with a known no-effect
   observation; they never dispatch a prefix.
8. OAuth v1 refreshes proactively before protected-resource dispatch only.
   After a protected request, no 401/403, plugin claim, header, or OAuth string
   authorizes reactive refresh, runtime scope step-up, or replay. A typed
   independently proven no-effect result requires explicit reauthorization and
   a new Run; without that proof, tool-effect uncertainty wins.
9. While old-Shell compatibility is promised, ADR-146's legacy global default
   remains unchanged. Function-tool profiles are opt-in; making one the global
   default is a future compatibility-ending or versioned decision.
10. OAuth v1 requires one RFC 8707 resource value on authorization, exchange,
    and refresh; advertised RFC 9207 support and one exact issuer value on every
    callback; and three non-substitutable network policies for OAuth control
    plane, typed bearer data plane, and MCP data plane. An incompatible
    provider is non-ready rather than receiving an exception.
11. A pending browser ceremony may be cancelled or freshly restarted only
    while Core proves that no exchange request byte left. After exchange
    dispatch, surfaces refuse restart and use inspection/reconciliation without
    replay; a replacement begun from `outcome_unknown` cannot erase that prior
    uncertainty unless a new admitted generation actually commits.
12. Connect/Reconnect has two non-interchangeable approvals. The user first
    approves only bounded public metadata discovery. After Core has preserved
    the complete authorization-server candidates and proved one exact
    registration-constrained issuer, the user separately approves browser
    navigation, code exchange, and the proposed same-scope maintenance grant.
    Neither approval record nor its phase-specific presenter decision authorizes
    the other stage, and failure or expiry never turns
    the flow into implicit consent.

## Architecture Slice

```text
saved Agent profile
  -> exact selected tool binding ids + Core-issued options snapshot
  -> Core prepares and seals finite BoundAgentTool set
  -> tool-aware model provider returns assistant output or one proposal
  -> Core resolves alias and validates arguments
  -> policy/grant/budget and required operation-approval gates
  -> one tool Move, one-use invocation seal, and final currentness fence
  -> typed integration capability OR remote-MCP gateway capability
  -> private bounded result material behind an opaque live handle
  -> validated observation + opaque ordered-transcript handle to Engine
  -> each later tool-aware model call consumes a fresh one-use release seal
  -> Core reconstructs the ordered exchange and dedicated untrusted frames
  -> final answer plus durable metadata-only tool receipts
```

MCP and provider-native model protocols remain in edge adapters. The kernel
owns only stable tool binding, authority, lifecycle, observation, receipt, and
authorization primitives. The Web Shell and HTTP surface never import a plugin
or read durable storage directly.

## Exact Contract Inventory

The exact identities, schemas, limits, semantic bytes, and digests are frozen
by the Accepted ADR companions. Those coordinates govern this inventory.

### Model and Agent profiles

| Purpose | Exact identity |
| --- | --- |
| Text tool-aware model contract | `model.infer.tools.v1` |
| Text tool-aware semantic profile | `model.infer.semantics.tools.v1` |
| Text tool-aware request | `model.infer.request.tools.v1` |
| Contextual tool-aware model contract | `model.infer.contextual_tools.v1` |
| Contextual tool-aware semantic profile | `model.infer.semantics.contextual_tools.v1` |
| Contextual tool-aware request | `model.infer.request.contextual_tools.v1` |
| Shared tool-aware response | `model.infer.response.tools.v1` |
| Closed provider-visible definition fields | `tool_definitions` / `tool_definition_set_digest` |
| Closed prior-exchange request field | `tool_exchange` |
| Existing base model-inference authority scope | `model.infer.authority_scope.v1` |
| Text Agent profile | `agent.run.sequential.conversation_function_tools_trusted_host.v1` |
| Text Agent request | `agent.run.request.sequential_conversation.v2` |
| Contextual Agent profile | `agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1` |
| Contextual Agent request | `agent.run.request.sequential_conversation_contextual.v3` |
| Shared Agent provider result | `agent.run.provider_result.v1` |
| Text semantic profile | `agent.run.semantics.sequential.conversation_function_tools_trusted_host.v1` |
| Contextual semantic profile | `agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v1` |
| Preset family | `agent.run.composition_preset.sequential_function_tools_trusted_host.v1` |
| Sealed binding | `agent.run.sequential.binding.v2` |
| Scope-free saved tool selection | `agent.tool.binding.v1` |
| Ordered saved tool-selection root | `agent.tool.binding_set.v1` |
| Worker context | `agent.run.sequential.provider_context.v2` |
| Worker callback error | `agent.run.sequential.callback_error.v2` |
| Tool definition | `agent.run.sequential.bound_tool_definition.v1` |
| Tool proposal | `agent.run.sequential.tool_proposal.v1` |
| Tool observation | `agent.run.sequential.tool_observation.v1` |
| Private tool result material | `agent.run.sequential.tool_result_material.v1` |
| Untrusted model result frame | `model.infer.tool_result.untrusted.v1` |
| Untrusted known-failure/rejection frame | `model.infer.tool_observation.untrusted.v1` |
| Tool Move | `agent.run.tool_invocation.v1` |
| Host-private invocation operation seal | `agent.run.tool_invocation.operation_seal.v1` |
| Finite pre-Run tool delegation allowance | `agent.run.tool_delegation_allowance.v1` |
| Run-sealed dynamic leaf consumer requirement | `agent.run.tool_leaf_consumer_requirement.v1` |
| Content-free per-operation approval record | `agent.run.tool_operation_approval.v1` |
| Web Shell presenter decision proof | `agent.run.web_shell_tool_operation_presenter_proof.v1` |
| Typed contract policy baseline | `agent.tool.contract_policy.v1` |
| Tool policy | `agent.tool.policy.v1` |
| Aggregate tool-options snapshot | `agent.tool.options_snapshot.v1` |
| Persistent grant requirement | `agent.tool.grant_requirement.v1` |
| Agent tool-use coordinator steward | `ai.branespace.core.agent_runtime` |
| Worker callback request/response frames | `agent.run.tool_use.request.v1` / `agent.run.tool_use.response.v1` |
| Per-selection Agent tool-use authority scope | `agent.run.tool_use.authority_scope.v1` |
| Text model tools authority scope | `model.infer.tools.authority_scope.v1` |
| Contextual model tools authority scope | `model.infer.contextual_tools.authority_scope.v1` |
| Existing non-function-tool conversation-context egress scope | `agent.run.conversation_context_egress_authority_scope.v2` |
| Function-tool conversation-context egress scope | `agent.run.conversation_context_egress_authority_scope.v3` |
| Host-private per-result operation seal | `agent.run.tool_result_release.v1` |
| MCP catalog contract and semantics | `mcp.catalog.read.v1` / `mcp.catalog.read.semantics.v1` |
| MCP catalog authority scope | `mcp.catalog.read.authority_scope.v1` |
| MCP catalog source-only declarative caller | `ai.branespace.core.remote_tool_catalog_caller` |
| MCP invocation contract and semantics | `mcp.tool.invoke.v1` / `mcp.tool.invoke.semantics.v1` |
| MCP invocation authority scope | `mcp.tool.invoke.authority_scope.v1` |
| MCP catalog request/response | `mcp.catalog.read.request.v1` / `mcp.catalog.read.response.v1` |
| MCP invocation request/response | `mcp.tool.invoke.request.v1` / `mcp.tool.invoke.response.v1` |
| Normalized dynamic arguments schema | `agent.tool.arguments_schema.v1` |
| Canonical JSON encoding | `branespace.canonical_json.v1` |
| Typed capability projection facet | `agent.tool.projection.v1` |
| Typed request projection | `agent.tool.request_projection.v1` |
| Typed response projection | `agent.tool.response_projection.v1` |
| Model/tool compatibility facet | `model.infer.tool_contract_compatibility.v1` |
| Remote MCP source facet | `agent.tool.remote_source.v1` |
| Remote MCP gateway-client runtime | `agent.tool.remote_client.v1` |
| One-operation cross-plugin connection context | `agent.tool.remote_connection_context.v1` |
| Immutable remote endpoint projection | `agent.tool.remote_endpoint_projection.v1` |
| Remote-client options snapshot | `agent.tool.remote_client_options_snapshot.v1` |
| Normalized remote-source binding | `agent.tool.remote_source.binding.v1` |
| OAuth source/registration selection | `connection.authorization.oauth.client_registration_selection.v1` |
| OAuth authorization-server candidate set | `connection.authorization.oauth.authorization_server_candidates.v1` |
| OAuth deterministic issuer-selection proof | `connection.authorization.oauth.issuer_selection.v1` |
| OAuth endpoint projection | `connection.authorization.oauth.endpoint_projection.v1` |
| OAuth resource/endpoint binding | `connection.authorization.oauth.resource_endpoint_binding.v1` |
| Typed OAuth protected-resource compatibility facet | `connection.authorization.oauth.protected_resource_compatibility.v1` |
| OAuth credential-candidate validation fact | `connection.authorization.oauth.credential_candidate.validation.v1` |
| Custom remote-source brane | `agent.tool.remote_source.custom.v1` |
| Custom source/connection relation | `agent.tool.remote_source.connection.v1` |
| Agent-tools plugin contract leaf | `branespace.plugin_api.contracts.agent_tools_v1` |
| Tool-aware model plugin contract leaf | `branespace.plugin_api.contracts.model_infer_tools_v1` |
| MCP catalog plugin contract leaf | `branespace.plugin_api.contracts.mcp_catalog_read_v1` |
| MCP invoke plugin contract leaf | `branespace.plugin_api.contracts.mcp_tool_invoke_v1` |
| Agent-tool contribution runtime leaf | `branespace.plugin_api.runtime.agent_tool_contributions_v1` |
| Agent provider-context runtime leaf | `branespace.plugin_api.runtime.agent_run_provider_context_v2` |
| Remote-tool client runtime leaf | `branespace.plugin_api.runtime.remote_tool_client_v1` |
| Remote-connection context runtime leaf | `branespace.plugin_api.runtime.remote_connection_context_v1` |
| OAuth authorization brane | `connection.authorization.oauth.record.v1` |
| OAuth authorization/connection relation | `connection.authorization.oauth.connection.v1` |
| Trusted OAuth client registration | `connection.authorization.oauth.client_registration.v1` |
| OAuth client-registration declaration | `connection.authorization.oauth.client_registration_declaration.v1` |
| Local-operator registration/source relation | `connection.authorization.oauth.client_registration.source.v1` |
| OAuth registration canonical source | `kernel.connection_authorizations.oauth` |
| OAuth registration publish/retire events | `kernel.connection_authorization.oauth.client_registration.published` / `kernel.connection_authorization.oauth.client_registration.retired` |
| OAuth authorization profile | `connection.authorization.oauth.authorization_code_pkce.v1` |
| OAuth network binding | `connection.authorization.oauth.network_binding.v1` |
| Typed OAuth protected-resource network policy | `oauth_protected_resource_strict.v1` |
| Universal bearer-response release guard (exact steward `ai.branespace.core.connections`) | `connection.bearer_response_guard.v1` |
| OAuth public-metadata adapter facet | `connection.authorization.oauth.public_metadata_adapter.v1` |
| OAuth public-metadata runtime contribution | `connection.authorization.oauth.public_metadata_runtime.v1` |
| OAuth adapter membrane | `connection.authorization.oauth.public_metadata_membrane.v1` |
| OAuth adapter request/result | `connection.authorization.oauth.public_metadata.request.v1` / `connection.authorization.oauth.public_metadata.result.v1` |
| OAuth protected-resource context | `connection.authorization.oauth.protected_resource_context.v1` |
| OAuth private effect context | `connection.authorization.oauth.effect_context.v1` |
| OAuth private effect transport | `connection.authorization.oauth.effect_transport.v1` |
| OAuth one-use private effect result sink | `connection.authorization.oauth.effect_result_sink.v1` |
| OAuth direct initiator | `connection.authorization.oauth.initiator.v1` |
| OAuth content-free metadata-discovery approval record | `connection.authorization.oauth.metadata_discovery_approval.v1` |
| OAuth content-free browser-ceremony approval record | `connection.authorization.oauth.ceremony_approval.v1` |
| OAuth Web Shell presenter decision proof | `connection.authorization.oauth.web_shell_presenter_proof.v1` |
| OAuth dedicated effect invocation | `connection.authorization.oauth.effect_invocation.v1` |
| OAuth dedicated effect trace | `connection.authorization.oauth.effect_trace.v1` |
| OAuth effect-traced canonical fact | `kernel.connection_authorization.oauth.effect.traced` |
| OAuth plugin contract leaf | `branespace.plugin_api.contracts.connection_authorization_oauth_v1` |
| OAuth plugin runtime facade | `branespace.plugin_api.runtime.connection_authorization_v1` |
| OAuth metadata capability family | `connection.authorization.oauth.metadata.read.v1` / `connection.authorization.oauth.metadata.read.semantics.v1` / `connection.authorization.oauth.metadata.read.request.v1` / `connection.authorization.oauth.metadata.read.response.v1` |
| OAuth browser-launch capability family | `connection.authorization.oauth.browser.launch.v1` / `connection.authorization.oauth.browser.launch.semantics.v1` / `connection.authorization.oauth.browser.launch.request.v1` / `connection.authorization.oauth.browser.launch.response.v1` |
| OAuth code-exchange capability family | `connection.authorization.oauth.code.exchange.v1` / `connection.authorization.oauth.code.exchange.semantics.v1` / `connection.authorization.oauth.code.exchange.request.v1` / `connection.authorization.oauth.code.exchange.response.v1` |
| OAuth token-refresh capability family | `connection.authorization.oauth.token.refresh.v1` / `connection.authorization.oauth.token.refresh.semantics.v1` / `connection.authorization.oauth.token.refresh.request.v1` / `connection.authorization.oauth.token.refresh.response.v1` |
| Fixed OAuth effect providers | `ai.branespace.core.connections.oauth_metadata` / `ai.branespace.core.connections.oauth_browser_launch` / `ai.branespace.core.connections.oauth_code_exchange` / `ai.branespace.core.connections.oauth_token_refresh` |
| OAuth metadata scope | `connection.authorization.oauth.metadata.scope.v1` |
| OAuth browser-launch scope | `connection.authorization.oauth.browser_launch.scope.v1` |
| OAuth code-exchange scope | `connection.authorization.oauth.code_exchange.scope.v1` |
| OAuth refresh-maintenance scope | `connection.authorization.oauth.refresh_maintenance.scope.v1` |
| Host-private metadata operation seal | `connection.authorization.oauth.metadata.operation_seal.v1` |
| Host-private browser-launch operation seal | `connection.authorization.oauth.browser_launch.operation_seal.v1` |
| Host-private code-exchange operation seal | `connection.authorization.oauth.code_exchange.operation_seal.v1` |
| Host-private refresh operation seal | `connection.authorization.oauth.refresh.operation_seal.v1` |
| Host-private access-token-release operation seal | `connection.authorization.oauth.access_token_release.operation_seal.v1` |
| Function-tool inspection | `agent.run.sequential.function_tool_inspection.v1` |
| Durable turn receipt page | `conversation.turn.tool_receipt_page.v1` |
| Existing conversation context-selection contract | `conversation.turn.context_selection.v1` |
| Existing artifact context-selection contract | `conversation.turn.artifact_context_selection.v1` |

`agent.run.tool_use` names the providerless host coordinator/gate. It
deliberately has no versioned ADR-117 contract, semantic-profile identity,
provider coordinate, or runtime contribution. Only its worker callback frames
and per-selection authority scope are versioned public identities.

The two new Agent packages must register these complete exact tuples rather
than infer components from profile names:

| Capability | Execution profile | Semantic profile | Request | Provider result |
| --- | --- | --- | --- | --- |
| `agent.run` | `agent.run.sequential.conversation_function_tools_trusted_host.v1` | `agent.run.semantics.sequential.conversation_function_tools_trusted_host.v1` | `agent.run.request.sequential_conversation.v2` | `agent.run.provider_result.v1` |
| `agent.run` | `agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1` | `agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v1` | `agent.run.request.sequential_conversation_contextual.v3` | `agent.run.provider_result.v1` |

The current request schema bodies and final `agent.run.sequential.response.v1`
can remain unchanged. The saved profile and binding, not the user request,
select tools. The two new model requests remain separate so attachment absence
is not represented by an optional union.

The OAuth steward publishes four separate ADR-117 capability packages, not one
generic dispatcher: `connection.authorization.oauth.metadata.read.v1`,
`connection.authorization.oauth.browser.launch.v1`,
`connection.authorization.oauth.code.exchange.v1`, and
`connection.authorization.oauth.token.refresh.v1`, each with its matching
semantic profile, request, response, host provider, ADR-118 sidecar, and the
scope or operation seal named above. Their exact policy floors are:

| Capability | Risk | Effect | Authority scope |
| --- | --- | --- | --- |
| `connection.authorization.oauth.metadata.read` | `high` | `read_only` | `connection.authorization.oauth.metadata.scope.v1` |
| `connection.authorization.oauth.browser.launch` | `high` | `external_navigation` | `connection.authorization.oauth.browser_launch.scope.v1` |
| `connection.authorization.oauth.code.exchange` | `critical` | `credential_mutation` | `connection.authorization.oauth.code_exchange.scope.v1` |
| `connection.authorization.oauth.token.refresh` | `critical` | `credential_mutation` | `connection.authorization.oauth.refresh_maintenance.scope.v1` plus one-use refresh seal |

These four packages are rejected by ADR-034's generic invocation and trace
path. They use only `connection.authorization.oauth.effect_invocation.v1`,
which carries either the one-shot
`connection.authorization.oauth.initiator.v1` fixed to
`local.node.operator` with trusted `local.cli | local.http` origin, or the
manifest-declared `ai.branespace.core.connections` refresh caller. It binds
only metadata commitments, never OAuth payloads or credentials. Every final
attempt joins the authorization operation to one sanitized
`connection.authorization.oauth.effect_trace.v1` fact; trace failure never
reinvokes an effect. Integration, connection-owner, tool, gateway, and metadata-
adapter plugins perform none of these effects.

The refresh maintenance grant is the capability-specific five-field key:
caller plugin, capability name, `risk_class=critical`, exact authority-scope
schema id, and scope digest. ADR-010's generic three-field grant remains
unchanged and cannot satisfy it.

```text
caller_plugin_id: ai.branespace.core.connections
capability_name: connection.authorization.oauth.token.refresh
risk_class: critical
authority_scope_schema_id: connection.authorization.oauth.refresh_maintenance.scope.v1
authority_scope_digest
```

Every typed package first requires an independent inert contract-steward
declaration with this closed shape:

```text
schema_id: agent.tool.contract_policy.v1
schema_version: 1
contract_steward_plugin_id
capability_name
contract_id
contract_digest
request_projection_digest
response_projection_digest
effect_floor
data_egress_floor
result_custody_class
result_limit_class
settlement_evidence_class
retry_class
network_policy_class
approval_class
operation_approval_class
```

Its canonical digest is the typed lane's base-policy coordinate. The inert
declaration stages atomically with the exact ADR-117 package and both steward-
owned projection sidecars, grants no authority, and supplies no handler. Core
revalidates the steward activation, contract/projection coordinates, and
declaration digest at profile preparation and before every call. Missing,
duplicate, stale, or mismatched declarations make the typed projection
ineligible. A provider policy cannot author, replace, select, or recursively
serve as its own baseline, even if one plugin id occupies both steward and
provider roles.

`agent.tool.policy.v1` is the separate closed provider sidecar binding the exact
package/provider to conservative Agent-use risk and to the independent
contract-policy baseline. Its `contract_policy_digest` is mandatory and must
equal the steward declaration for `typed_capability`; it is null for
`remote_mcp`, whose base rows are host-fixed. The provider sidecar stages with
the provider or remote client, projection, ADR-117 reference, and ADR-118
sidecar. The prepared binding—not either sidecar—joins those facts to the
selected source, connection, authorization, grants, disclosure scopes, budgets,
and recovery. Its closed
`operation_approval_class` remains independent of durable grants: `run_delegated`
is allowed only for an effectively read-only typed projection and uses a
presenter-approved bounded set of fully materialized canonical request
commitments sealed before Run creation as
`agent.run.tool_delegation_allowance.v1`. It contains no predicate, wildcard,
range, deferred model value, or remotely supplied value. `per_operation`
requires one exact-request approval record to reach `approved` after argument
validation and then be atomically consumed with Move creation. Every other typed tool and arbitrary MCP is `per_operation`; the
remote catalog read remains the separate no-operation-approval case.

The provider sidecar's exact fields are:

```text
schema_id: agent.tool.policy.v1
schema_version: 1
provider_id
provider_plugin_id
capability_name
contract_steward_plugin_id
contract_id
contract_digest
contract_policy_digest | null
activated_manifest_digest
runtime_artifact_revision
source_class: typed_capability | remote_mcp
risk_floor
effect_floor
data_egress_floor
result_custody_class
result_limit_class
settlement_evidence_class
retry_class
network_policy_class
approval_class
operation_approval_class
```

The remote catalog policy is fixed to high/read-only, external-provider egress,
untrusted bounded closed-JSON custody, contract-typed settlement,
pre-dispatch-only retry, `remote_mcp_strict`, persistent exact-source grant, and
no operation approval. Remote invoke is fixed to critical/unclassified-
external effect, external-provider egress, untrusted bounded text plus canonical
JSON, unclassified settlement, pre-dispatch-only retry, `remote_mcp_strict`,
persistent exact-tool grant, and `per_operation` approval. Typed projections
have no generic or plugin-chosen default policy tuple. Core admits one only
when it recognizes a complete base tuple at the exact contract-policy and
provider-policy coordinate, derived from the capability's activation-admitted
authority contract and independent `agent.tool.contract_policy.v1`
declaration. The matching `agent.tool.policy.v1` is joined afterward; it does
not participate in deriving its own baseline. That tuple fixes effect, data egress,
result custody and limit, settlement evidence, retry, network, durable
approval, and operation approval; active-provider risk remains independently
fixed by its descriptor. A missing field, unknown coordinate, ambiguous
mapping, or incomplete tuple makes the typed projection ineligible.

Core then performs only closed joins. Risk may move upward only under
`low < medium < high < critical`; `physical.*` and any incomparable value fail
closed. Before taking the maximum of active-provider risk, sidecar risk, and
host floor, reject a sidecar risk below the exact active-provider risk; the
maximum cannot repair a false provider declaration. Effect may move upward only under
`read_only < idempotent_write < non_idempotent_write <
unclassified_external`, and reject a provider-sidecar effect below the
independent contract-steward effect floor before that join. Retry may move only from `pre_dispatch_only` to the
stricter `none`. Data egress, custody, result limit, settlement evidence,
network, `approval_class`, and operation-approval values must exactly equal the
recognized base tuple. Host policy may raise risk/effect, reduce retry, or
reject; neither Core nor a plugin supplies defaults, compares categorical
values, coerces a mismatch, or invents another ordering. Thus an unknown typed
contract remains unusable until Core recognizes its complete exact base tuple.

The host-owned `agent.run.tool_use` coordinator gate is always `critical` risk;
that floor is not a provider claim and cannot be lowered by the Agent caller or
a leaf policy.
Neither a durable grant nor operation approval creates physical-resource or
financial-transfer authority. Reject every known physical-actuation or
regulated-financial operation as ineligible in v1; it requires a future typed
contract with explicit resource, principal, locking, limit, and approval
semantics. Arbitrary MCP remains conservatively warned as potentially
destructive, financial, or physical, but Branespace neither grants those
recognized authorities nor claims it can detect a dishonest server's hidden
effect.

Every `per_operation` lane uses one exact host-owned, content-free
`agent.run.tool_operation_approval.v1` record. Its states are `prepared |
approved | consumed | denied | expired | invalidated`, with only
`prepared -> approved -> consumed`, `prepared -> denied`, and
`prepared | approved -> expired | invalidated` admitted. Only after argument validation and
before Move creation does Core create `prepared` and ask the
trusted presenter to render the host-authored tool/destination, effect warning,
egress class, and bounded canonical arguments. The record commits schema,
approval/challenge, state/revision, Job/Run/worker/source-Move/proposal/call-ordinal, execution-
profile and saved-binding digests, Agent-use and leaf scopes, dynamic leaf-
consumer requirement, provider/package/artifact, optional connection/
authorization/resource, destination model, canonical-request and trusted-
rendering digests, effect/egress/result-disclosure classes, presenter origin and
session, optional presenter-decision-proof digest, issued-at, deadline, and
nonce. It contains no raw argument, result,
credential, secret, setting, or remote text. Validated arguments remain in
private bounded proposal custody. A Web decision additionally requires the
one-use MAC-authenticated
`agent.run.web_shell_tool_operation_presenter_proof.v1`, bound to the presenter
session, approval/challenge, exact approve/deny decision, rendering/request
commitments, actor/fingerprint/authority/Origin, expiry, and nonce under a host-
issued memory-only session key. A verified controlling-terminal CLI decision
uses the distinct `local.cli` branch and a null Web-proof digest. HTTP bearer and
idempotency prove only transport authority, never consent. Denial,
cancellation, expiry, independently proven presenter-session loss/change, or parent drift moves the
record to its exact non-effect state. Core atomically CASes `approved ->
consumed` with call-budget reservation, Move creation, pre-effect intent, and
the one-use invocation seal, which commits the approval id, approved-record
digest, and consumed revision. CAS loss or uncertain readback dispatches
nothing. The record is neither a grant nor a substitute for any persistent
scope.

For every exact selected tool, Core derives one closed requirement bundle
containing its persistent `agent.run.tool_use.authority_scope.v1` grant and its
leaf-effect grant under the typed capability's existing exact scope or
`mcp.tool.invoke.authority_scope.v1`. Core also derives one profile-level
`model.infer.tools.authority_scope.v1` or
`model.infer.contextual_tools.authority_scope.v1` grant for the complete exact
tool set, plus the exact
`agent.run.conversation_context_egress_authority_scope.v3` grant required by
both new profiles. The model-tools scope covers admitted definitions and
bounded successful result material sent to that exact model; the v3 context
scope separately authorizes conversation and selected-artifact materialization
and commits the already-derived model-scope digest. Its predecessor v2 cannot
authorize a function-tool profile. One explicit preset action atomically
authorizes every missing scope in the complete current requirement set;
individual requirements remain explicitly revocable. All applicable scopes
must be current before context/definition release and dispatch, and the v3
context, source tool-use, and profile-level model-tools scopes are revalidated
before every model/result release. A missing or revoked per-tool Agent-use or leaf scope
disables that exact tool with `effect_certainty=no_effect`; a missing or revoked
profile-level model scope prevents further tool-aware model disclosure rather
than being misreported as one tool's failure. Revoking an Agent-use scope
affects that selection; revoking a leaf scope affects every path that depended
on that exact shared leaf grant; revoking the profile-level model-tools scope
blocks all definitions and result disclosures for that profile. Surfaces must
show this Core-derived blast radius rather than claiming that every requirement
belongs to only one tool.

Before deriving any of those scopes, Core canonicalizes the complete ordered
saved-profile tool-binding records into one independent
`saved_profile_tool_binding_set_digest`. The model, v3 context, and every
per-tool scope commit that same root, which also commits every permitted result
source and both typed projection digests, plus the typed contract-policy and
provider-policy digests. No scope digest contributes to that root. The v3
context scope may commit the already-derived model-scope digest,
but the model scope never commits the context scope, keeping derivation acyclic.

For every OAuth-backed selected tool,
`agent.run.tool_use.authority_scope.v1` carries a non-null
`oauth_resource_indicator_digest` and `resource_endpoint_binding_digest`.
Its `oauth_protected_resource_compatibility_digest` and
`oauth_protected_resource_network_policy_digest` are non-null exactly for an
OAuth-backed `typed_capability`, and null for unauthenticated, static-secret,
and `remote_mcp` selections. Those orthogonal OAuth commitments do not widen
`agent.tool.policy.v1.network_policy_class`, whose closed values remain
`none | remote_mcp_strict`. OAuth-backed MCP catalog and invoke scopes carry
the non-null `oauth_resource_indicator_digest` and downstream
`resource_endpoint_binding_digest` alongside their existing OAuth selection,
authorization, protected-resource, and endpoint commitments, but never carry
the typed compatibility or typed protected-resource network-policy digests.
For `remote_mcp`, the Agent-use and both MCP scopes carry jointly non-null
`bearer_response_guard_digest` and
`recipient_confidentiality_acceptance_digest` exactly when the source is
`static_bearer` or `oauth_bearer`, and both are null for unauthenticated
sources. For `typed_capability`, the Agent-use fields are jointly non-null only
for ADR-160's OAuth protected-resource compatibility/context path and null for
secretless/local typed tools. All bearer lanes use the same
`ai.branespace.core.connections`-stewarded
`connection.bearer_response_guard.v1` identity and digest; the remote static
lane invents no OAuth coordinate. A typed projection whose selected provider
directly requires any ADR-074 connection secret is ineligible for a v1 Agent
profile unless ADR-160 OAuth compatibility/profile/context replaces that
access. Core never guesses Bearer semantics from a secret name or header, and
legacy `ProviderInvocationContext` gains no raw-response method. A catalog
grant cannot be authorized until the exact recipient and catalog/Shell/model
disclosure limitation has been presented and accepted.
The host-private `agent.run.tool_invocation.operation_seal.v1` copies the same
Agent-use OAuth and bearer-response fields with the same nullability and
revalidates every committed parent before one-use consumption.

Remote catalog discovery separately requires a source-level
`mcp.catalog.read.authority_scope.v1` grant and an explicit discover/refresh
command. Its exact grant holder/caller is the active source-only declarative
plugin `ai.branespace.core.remote_tool_catalog_caller`; neither the inert tools
steward, gateway provider, source owner, nor user client may substitute. That
grant authorizes no invocation, and profile authorization does
not perform discovery. `agent.run.tool_result_release.v1` is not a grant. It is
a fresh host-private, one-use operation seal for one disclosure ordinal,
binding the reusable ordered Run transcript and exact successful result to the
Run and worker generation, source tool-use-scope digest, source Move,
result-material and typed response-projection digests, destination model-tools
scope, the exact bearer response-admission digest when required, model-call
ordinal, disclosure class, deadline, and nonce. Consuming the
seal does not consume the transcript handle; a later ordered model call needs a
fresh seal and the next bounded ordinal.

### Tool contribution classes

A typed integration registers its ordinary exact capability provider and one
narrow `agent.tool.projection.v1` runtime facet. The facet contains only bounded
public presentation plus request-projection, response-projection, contract-
policy, and provider-policy digests; it cannot attach a handler, author policy,
or choose a different contract after publication. Eligibility requires the
contract steward's exact `agent.tool.request_projection.v1`,
`agent.tool.response_projection.v1`, and `agent.tool.contract_policy.v1`
sidecars, plus the provider's independently matching `agent.tool.policy.v1`.
Its `agent_tool_contract_policy_digest` is non-null and exact for this typed
lane; a remote-MCP binding uses null and cannot cite a steward declaration.
The request projection is closed top-level identity mapping: Core
inserts the fixed schema version and copies every other model-authorable field
without defaults, coercion, renaming, computation, or plugin execution. Any
connection, provider, resource, authority, approval, secret, credential,
routing, idempotency, or host-operation selector is ineligible, and the durable
leaf scope must be derivable completely before Run creation. The response
projection copies only an ordered steward-declared set of already validated,
model-disclosable top-level fields under their original names into a new closed
canonical object. Credentials, private identifiers, authority, routing,
fetchable links, and provider diagnostics are ineligible. Both projection
digests and the contract-policy digest are sealed through the projection,
prepared binding, per-selection Agent-use scope, and call-time currentness.

The remote gateway instead exposes distinct capability-specific providers for
these static conservative packages:

```text
mcp.catalog.read.v1  risk=high
mcp.tool.invoke.v1   risk=critical, effect=unclassified
```

Both packages use fixed, bounded canonical-JSON outer requests and responses.
The outer MCP invocation request has exactly `schema_version`,
`observed_catalog_digest`, `remote_tool_id`, `definition_digest`,
`arguments_schema_digest`, `arguments_schema_canonical_json`,
`arguments_canonical_json`, and `request_commitment_digest`. Both canonical-
JSON values are bounded strings, never open dynamic objects. Core rejects
duplicate keys and non-canonical encoding, parses the argument object,
validates it against the normalized Run-sealed schema, serializes that same
schema, and commits both strings plus the operation into the request digest.
The gateway obtains the immutable schema again only through
`require_arguments_schema()`, verifies its bytes and digest, reparses and
revalidates the arguments, and calls
`mark_dispatch_started(request_commitment_digest)` before protocol translation.

The outer response has the required fields `schema_version`, `remote_tool_id`,
`definition_digest`, `status`, `request_commitment_digest`, and
`dispatch_evidence`, plus ordinary optional string properties
`result_schema_digest`, `failure_code`, `result_text`, and
`result_canonical_json`. Optional means omitted, not a nullable ADR-117 union.
The semantic validator makes presence discriminator-dependent. Success requires
`dispatch_evidence=remote_response_received`, omits `failure_code`, and contains
at least one bounded result field. Failure contains a sanitized `failure_code`
and omits both result fields. `proven_no_bytes_sent` is valid only when the host
dispatch marker was never consumed; a provider claim cannot override that host
fact. `remote_response_received` proves correlation, not absence of a partial
arbitrary-MCP effect. The response commitment must match the request and
operation context. Core duplicate-key and canonical-form checks any JSON result
before admitting private result material. Unsupported MCP content blocks,
resource links, embedded resources, media, sampling, elicitation, and arbitrary
extension fields are rejected rather than smuggled through the fixed envelope.
V1 admits only bounded text and bounded canonical JSON, separately or together;
ambiguous or unsupported result representations are invalid.

The catalog operation negotiates and validates remote runtime data. Each
selected remote descriptor is sealed beneath the gateway invocation contract
with exact connection, authorization, negotiated protocol, observed catalog,
name, and normalized-schema digests. Standard MCP supplies no conditional
schema-digest precondition on `tools/call`, so those digests prove only what
Core observed and validated. They never prove that the remote server retained
the same semantics. The effective authority is therefore the conservative
action “send this observed name and validated arguments to this exact bound
server,” not the server's advertised semantic claim. The model never supplies
the routing coordinates.

Do not add a manifest-level “inject tools” flag, a public tool callback, or a
general provider handler. The typed and remote source facets are inert exact
runtime metadata beside existing provider-contract sidecars. A connection-
owning integration plugin contributes `agent.tool.remote_source.v1` with its
exact connection type and declaration digest, one required top-level non-secret
`endpoint_setting_field`, `transport_class=streamable_http`, closed
`authentication_class=none | static_bearer | oauth_bearer`, compatible static
package digests, and optional OAuth authorization-profile plus inert
registration-requirement/declaration-selector fields. It carries no validated
client-registration id or digest. Activation proves that the same plugin owns
the connection type and that its exact closed settings schema requires the
named endpoint field as one bounded string. For `static_bearer`, the same
declaration must expose exactly the `bearer_token` secret requirement; v1 has no
other gateway-visible setting or secret mapping. The source facet does not name
or import a concrete gateway client, carry a handler, token, endpoint override,
network-policy override, or authority. A connection-owning plugin may separately contribute ADR-160's
inert, digest-bound client-registration declaration, but Core alone validates
and publishes it into the host catalog. Core admits an independently
chosen compatible active gateway-client binding for the static MCP packages
only from an explicit trusted-host selection in a Core-issued catalog; sole
availability or activation order selects none. The source and gateway may come
from different plugins without either making a cross-plugin call. Discovery
remains inert and activation still grants nothing. Dynamic client registration
is excluded from the first implementation.

User-owned custom sources take a separate host-owned durable path. Core creates
an event-backed brane of type `agent.tool.remote_source.custom.v1`, canonical
source `kernel.agent_tools`, with closed
`kernel.agent_tool.remote_source.created`,
`kernel.agent_tool.remote_source.updated`,
`kernel.agent_tool.remote_source.disabled`, and
`kernel.agent_tool.remote_source.deleted` events and an exact
`agent.tool.remote_source.connection.v1` relation. Updates append a positive
revision and new binding digest; ids are never reused and deletion is terminal.
Core normalizes either the plugin-facet or custom-brane origin into
`agent.tool.remote_source.binding.v1` with an exact closed discriminator and
nulls for the other variant. That binding commits the exact connection type and
declaration digest, transport/authentication classes, optional OAuth profile
and inert registration-requirement/declaration-selector fields, and the
endpoint-field projection digest. It carries no validated registration id or
digest. Source/relation/readiness tables are rebuildable projections. No custom
record fabricates a plugin facet or embeds endpoint or credential material.

For OAuth, Core later derives a separate
`connection.authorization.oauth.client_registration_selection.v1` from the
already complete source binding and one independently current validated
registration. The combined profile/operation binding seals both parent digests
and the derived selection digest. Neither parent embeds or hashes the other;
registration provenance may refer to a source revision or plugin release, but
the source never commits the later selection. This preserves a finite acyclic
publication/currentness order.

The same selection contract has a separate closed `typed_capability` parent
variant for an OAuth-backed typed tool: it commits the exact provider,
provider-plugin, activated artifact, contract package, typed contract-policy,
protected-resource-compatibility-facet, and authorization-profile digests and
omits the remote-source field. The
`remote_mcp` variant requires the normalized source binding and omits those
typed-provider fields. Core-issued options and setup commands bind one exact
consumer class; impossible mixtures reject. Both variants are downstream joins
and feed no selection digest back into any source, provider, declaration, or
registration preimage.

The gateway-client descriptor is only a jointly validated compatibility record
that binds distinct catalog and invoke provider ids, ADR-118 sidecars,
runtime-artifact identities, packages, and `agent.tool.policy.v1` digests; one
provider id never claims both capabilities. Each capability-specific provider
owns its own registered handler, package, policy, and currentness.
The host creates `agent.tool.remote_connection_context.v1` only after the exact
catalog or invoke scope is granted and current. That one-operation context
seals the normalized source binding and exact facet/brane variant, gateway
provider/plugin/artifact/capability, connection declaration and revision,
separate client-registration selection, OAuth resource-indicator,
resource-endpoint binding, and authorization binding when OAuth is used,
exact OAuth credential revision and one-use access-token-release-seal digest/
fence when OAuth-backed, and bearer-response-guard policy plus exact recipient-
confidentiality-acceptance digests whenever the source uses `static_bearer` or
`oauth_bearer`; it also seals operation id, deadline, and the
capability-specific network policy. The host extracts only the declared
endpoint field into one
immutable `agent.tool.remote_endpoint_projection.v1` containing connection-type
id, declaration digest, endpoint-field projection digest, transport and
authentication classes, the exact absolute HTTPS endpoint, and its digest. The
gateway receives that projection, never a connection settings mapping.

For an OAuth-backed selection, Core first derives the canonical RFC 8707
resource-indicator commitment solely from the authorization-profile id/digest,
fixed mechanism, registration-selection and selected-record digests, and
canonical protected-resource URI/digest. It contains no endpoint projection,
resource-endpoint binding, authorization binding, credential, or descendant
digest. Core independently derives
`connection.authorization.oauth.endpoint_projection.v1` from the exact
connection revision and registration-declared protected-resource endpoint
field. Its connection-type/declaration, endpoint-field projection, canonical
absolute HTTPS endpoint, and endpoint digest must equal the remote endpoint
projection for MCP (or the owning typed provider's sealed endpoint projection)
before credential access. Core then derives the downstream
`connection.authorization.oauth.resource_endpoint_binding.v1` over the exact
authorization generation, connection, registration-selection and selected-
record, authorization-profile, protected-resource, endpoint projection, fixed
audience mechanism and resource-indicator digest, match policy, canonical
origin, resource path, endpoint path, and resulting
digest. Scheme, normalized host, and effective port must match; the endpoint
path must equal the resource path or be its descendant at a slash-delimited
segment boundary. Both values reject userinfo, query, fragment, wildcard,
suffix/substring matching, redirect inheritance, and provider exceptions.

The acyclic order is source/declaration plus connection, validated record,
selection, the independent resource indicator and endpoint projection, resource-
endpoint binding, protected-resource observation, complete authorization-server
candidate set, authorization-server observation, issuer-selection proof,
network binding, then authorization binding. No descendant digest enters an
ancestor preimage. The authorization
binding, prepared profile, Agent-use and MCP catalog/invoke scopes, one-use
access-token release seal, and tool/catalog dispatch seal all commit its digest.
Core revalidates the entire join immediately before bearer release and again
immediately before protected-resource dispatch. A token for resource A can
never be released to endpoint B merely because each is independently current.

The context otherwise exposes exactly five operation-affine methods:
`require_arguments_schema()` returns the sealed normalized schema only on exact
digest match; `require_secret("bearer_token")` admits only the declared
`static_bearer` requirement; argument-free `require_oauth_access_token()`
releases only the admitted `oauth_bearer` token at the context's exact
credential revision; and
`mark_dispatch_started(request_commitment_digest)` atomically validates the
capability-specific catalog-read or invoke request/context and advances the
durable dispatch fence once. The gateway must call the marker before either
Bearer accessor and before any request byte may leave. For OAuth, its final CAS
also atomically wins or loses against refresh's credential-current-pointer CAS:
a loser fails before token release, while a winner acquires the exact operation/
credential-revision use fence. Only while that fence is held may
`require_oauth_access_token()` consume the one-use release seal and return that
same revision's token. Hold the fence through token release and known request
settlement so refresh cannot advance the pointer; crash or uncertain settlement
preserves it until explicit reconciliation resolves or supersedes it. The
marker returns no general authority or data, and anything after it is
conservatively possibly dispatched. Accessors return no reference or metadata,
Bearer values may populate only the fixed header to the sealed endpoint, and
the context becomes unusable on settlement or uncertainty even while an OAuth
use fence remains conservatively held.
Only after that same bearer dispatch returns may
`admit_bearer_response(bounded_response_bytes)` submit the exact bounded raw
response to the host guard and return only an opaque operation-affine raw-
response-admission handle. After the gateway returns its ordinary closed MCP
response, Core scans the canonical normalized bytes while the operation context
and, for OAuth, credential-use fence still hold, then joins that digest with the
raw handle into the final host-only response-admission digest. That digest is
operation state, never an ADR-117 request/response field or gateway-attached
value. No custody, projection, presentation, caller return, or model release
precedes it. The method is unavailable for
an unauthenticated source, cannot admit different bytes or a second response,
and grants no result-release authority.
Retained/cross-thread use fails closed. The context has no selector, default
resolver, vault, arbitrary secret reference, alternate origin, generic HTTP
client, permission broker, reusable token, settings mapping, or second dispatch
attempt. This is the exact ADR-074 cross-plugin connection exception; the
gateway never resolves another plugin's default directly.

Tool-aware model compatibility is not inferred from a model name or catalog.
Each provider publishes one inert
`model.infer.tool_contract_compatibility.v1` record for one exact model and one
contextual or non-contextual tools contract. Core derives and seals provider,
plugin, activated-manifest, runtime-artifact, facet, contract/schema, semantic-
profile, and exact model-options-observation evidence, and revalidates it at
profile preparation and before every model call. Missing, ambiguous, or stale
compatibility makes the new profile unavailable without fallback.

### Normalized schemas

The first tool-schema dialect should be a deliberately small, self-contained
JSON Schema subset with fixed limits for:

- total tools, name and description bytes, and aggregate catalog bytes;
- object properties, nesting depth, arrays, enums, and scalar bounds;
- canonical unique keys and signed 64-bit integers;
- request and result bytes; and
- exactly one proposal per model response and bounded call count per Run.

Reject remote references, recursive schemas, extension-defined headers,
provider code, defaults that manufacture arguments, and unsupported union
semantics. Normalize before hashing. A catalog entry that is individually
invalid may be omitted with a sanitized diagnostic; duplicate identities,
ambiguous pagination, or incomplete catalog settlement make the complete source
unsealable.

Provider-visible definitions cross only the ordinary request fields of the two
exact ADR-117 model packages. Each request has a bounded ordered
`tool_definitions` array plus `tool_definition_set_digest`; every closed entry
contains exactly bounded-string `tool_alias`, `public_name`,
`public_description`, `arguments_schema_digest`,
`arguments_schema_canonical_json`, and `definition_digest`. The schema value is
the `branespace.canonical_json.v1` string for the already normalized
`agent.tool.arguments_schema.v1`, never an open object. Core reparses with
duplicate-key rejection, revalidates schema/digest, orders by sealed profile
ordinal, and derives the set and ADR-117 request digests over the exact bytes
and saved binding-set root; the provider adapter repeats canonical/digest checks
before native translation. Provider context exposes no definition getter.

The same closed request carries a bounded ordered `tool_exchange` array. Its
fixed entries discriminate proposal, successful result, or known failed
observation; dynamic arguments and structured results are only bounded
canonical-JSON strings, while text/correlation/settlement/effect/recovery/
diagnostic values remain closed ordinary scalars. Core reconstructs it only
from the sealed ordered transcript under the fresh result-release seal, and the
per-call ADR-117 request digest covers all bytes. No transient handle, open
object, provider-native call id, raw provider payload, or side channel crosses
the package. ADR-159's companion freezes both arrays' exact fields, presence
rules, bounds, digest preimages, and vectors.

Exact keyword lists, canonicalization/Unicode/signed-64-bit-integer rules and ceilings,
vectors, and the custom-source event/relation payload and replay invariants must
move into ADR-159's single exact normative companion during acceptance, as the
current Proposed decision requires. No companion is live while the ADR remains
Proposed, and it introduces no independent architectural choice.

One provider response is either assistant output, exactly one structurally
valid proposal, or sanitized malformed/unsupported evidence. Mixed assistant
and tool output, zero/duplicate alternatives, or two or more proposals become
one closed malformed-proposal response; Core records one bounded no-dispatch
rejection and does not execute a prefix. A successful tool result remains
private bounded material in an ordered Run-scoped transcript with its proposal
and Move correlation. The Engine receives only an identity-only transcript
handle and the closed observation, never the result material. On each later
authorized tool-aware model call, Core resolves the ordered transcript, mints
and consumes a fresh one-use result-release seal and disclosure ordinal, and
constructs `model.infer.tool_result.untrusted.v1` with exactly
`schema_version`, `model_call_id`, `tool_alias`, `settlement`, `content_class`,
and the optional string properties `text_content` and
`canonical_json_content`. The closed `content_class` enum is exactly `text`,
`canonical_json`, or `text_and_canonical_json`: `text` requires only
`text_content`, `canonical_json` requires only `canonical_json_content`, and
`text_and_canonical_json` requires both. The discriminator determines exact
presence, and every unused content property is omitted rather than null. The
dedicated frame preserves correlation and content kind without converting
remote text or JSON into instructions, authority, routing, or host activity. Known failed
settlements and proposal rejections instead use only
`model.infer.tool_observation.untrusted.v1` with closed failure, effect,
stage, recovery, and diagnostic fields and no remote text, arguments, results,
URLs, or provider body. The first MCP result dialect admits only bounded UTF-8
text and bounded canonical JSON. The transcript cannot be reordered,
duplicated, substituted, or resolved across Runs; its material becomes
unreachable on turn terminalization, cancellation, worker/session loss, or
bounded transcript-budget exhaustion.

Bearer-authenticated response release has an explicit confidentiality TCB: the
selected protected-resource recipient is trusted only not to reflect or
reversibly encode the credential in its response; its content remains
semantically untrusted and prompt-injection-capable. Presenter and policy
admission must disclose both that the resource receives the bearer and every
admitted recipient class, including an ordinary typed caller, catalog/Shell or
CLI presentation, and the selected model when applicable. If either treats the
recipient as hostile for confidentiality, response disclosure is ineligible
absent a reviewed typed sanitizer/authority boundary; arbitrary MCP has no such
sanitizer in v1.

Implement `connection.bearer_response_guard.v1` as the
universal host response-release policy for an OAuth-backed direct typed
capability, OAuth-backed typed Agent tool, and every static- or OAuth-bearer MCP
catalog read or invoke. Existing non-Agent/direct static-secret typed calls are
unchanged and outside this v1 boundary. Before
bounded raw bytes or any normalized derivative can enter a catalog/result
projection, log, trace, activity, receipt, Shell/CLI presentation, ordinary
caller result, Agent result custody, definition, or model-result frame, Core
must create the exact operation-affine response-admission digest. The context
retains the bearer only long enough for Core to compare bounded raw and
normalized text/canonical bytes with the exact operation-affine bearer and the
finite reversible wrapper encodings frozen by ADR-160's companion; a provider
or gateway cannot mint or bypass that digest. An exact or wrapper match makes
the payload unreachable and records only the closed
`credential_reflection_blocked` diagnostic in the already governed operation
settlement/receipt family. It releases nothing, creates no new event family,
and its committed fact atomically invalidates the exact recipient-
confidentiality-acceptance revision before any later bearer release. Every
dependent catalog, authorization/resource, typed-provider, Agent-tool, and
direct-caller readiness join becomes non-ready whether the hit came from a
catalog read or invocation. The same credential, source, provider, or
authorization generation cannot retry. Only explicit trusted-host repair may
revalidate recipient/source-or-provider/current-credential binding, create a
fresh governed presenter-and-policy acceptance revision, and rebind/regrant all
stale dependent scopes; refresh, polling, retry, or unchanged acceptance cannot
clear the fence. This never fabricates provider revocation or changes OAuth
lifecycle truth, and it never proves the external effect absent or authorizes
retry. This defense cannot detect arbitrary transforms,
encryption, or semantic encoding and is not a confidentiality guarantee.

A known failed observation with `effect_certainty=confirmed` must carry
`recovery=stop`: Core permits final-response construction with the limitation
but admits no later tool Move in that Run. A known failed observation with
`effect_certainty=no_effect` permits another Engine decision only when the
host-selected recovery policy and sealed budgets explicitly allow replanning.
Neither an error string nor a provider/MCP claim chooses these fields.

Remote tool names, descriptions, and progress text are likewise bounded
untrusted metadata. Host-owned provenance labels remain separate fields; remote
text is never concatenated into a system/developer prompt, permission meaning,
activity authority, or trusted display label. Provider adapters place only the
admitted metadata in the exact native tool-definition field and preserve its
untrusted source classification.

## Durable Data And Migration Plan

Durable events remain canonical. New tables are event indexes, current
projections, operation ledgers, or private secret-pointer custody; none becomes
a competing truth universe.

### Tool profile and receipt data

Add an additive preset family rather than adding a nullable JSON bag to existing
preset rows. Store selected tool bindings in a normalized ordered projection:

```text
preset id + preset revision + ordinal
tool binding id + source class
stable provider/plugin/tool and contract coordinates
activated manifest digest + exact runtime artifact revision
selected definition/schema digests
typed request/response projection digests when applicable
typed contract-policy digest when applicable + provider-policy digest
effective risk, effect, egress, result-custody/result-limit, settlement,
retry, network-policy, and operation-approval classes
exact model/tool compatibility and model-options-observation digests
remote source and selected gateway-client binding coordinates/digests
remote endpoint-projection and exact endpoint digests when applicable
selected catalog observation revision/digest when applicable
connection, client-registration-selection, and authorization binding digests
when applicable
OAuth endpoint-projection and resource-endpoint-binding digests when applicable
OAuth resource-indicator digest when applicable
OAuth typed protected-resource compatibility and network-policy digests when applicable
bearer-response-guard and recipient-confidentiality-acceptance digests for each
remote-MCP static/OAuth-bearer lane and typed OAuth lane; null for secretless/
local typed lanes, with direct-secret typed Agent lanes ineligible
Core-issued tool options snapshot id
Core-issued remote-client options snapshot id when applicable
```

Profile commands submit only catalog-issued binding ids and one expected
`tool_options_snapshot_id`. The snapshot is a bounded, immutable Core-issued
view over all contributing typed and MCP sources, their independent revisions,
their exact selected remote-client and OAuth registration-selection bindings,
and the selected preset revision;
clients never collapse several source revisions into one invented catalog
revision. Core materializes all other fields. Tool selection is part of the
preset event, not a mutable join that can silently change meaning. A remote
tool binding therefore preserves the exact independently selected gateway-
client binding; saving a profile never substitutes the sole currently active
client.

For a typed selection, the preset event and prepared binding preserve both the
non-null `agent_tool_contract_policy_digest` and provider-policy digest. The
per-selection `agent.run.tool_use.authority_scope.v1` commits the same contract-
policy digest; remote MCP instead requires that field to be null and relies on
its host-fixed source-class rows. Profile preparation and every call revalidate
the exact steward activation/declaration digest and provider sidecar match.
Steward drift makes the selection visibly unavailable and never falls back to
the provider sidecar as a policy baseline.

For every OAuth-backed selection the prepared binding also preserves the exact
resource-indicator and downstream resource-endpoint-binding digests. An OAuth-
backed typed selection additionally preserves the provider-owned
`connection.authorization.oauth.protected_resource_compatibility.v1` facet
digest and the `oauth_protected_resource_strict.v1` policy digest; an OAuth MCP
selection must leave those typed-only fields null. Preparation and every model
or tool call revalidate these exact values without coercing them into the
closed `agent.tool.policy.v1.network_policy_class` field.

The preset's scope-free saved binding pins the exact selected provider's
activated-manifest digest and runtime-artifact revision, plus the selected
remote endpoint projection, endpoint, catalog observation, definition and
schema coordinates when applicable. It does not pin unrelated providers or
invent a claim that the remote server still assigns those semantics. Each Run
revalidates every pinned parent and binds the exact current catalog observation
inside the host's bounded readiness window. Before every invoke, Core rechecks
the selected binding and every later observed catalog-refresh or list-change
fact without adding a speculative network read. An artifact, endpoint,
selected-tool, or bound catalog-coordinate drift makes the profile visibly
stale and requires explicit profile repair; Core never rewrites the saved root
merely because currently observed values look compatible.

Persist metadata-only events for:

- model proposal rejected before dispatch;
- the content-free pending per-operation approval fact, its revision, presenter-
  session affinity, expiry, and settlement, while arguments remain only in
  private bounded proposal custody;
- tool Move intent and dispatch fence;
- known terminal settlement;
- operation-approval denial/expiry/independently proven presenter loss and user action required; and
- ADR-134's terminal turn `outcome_unknown` fact after possible tool dispatch,
  without a tool-settlement or terminal Job, Run, or Move fact.

Raw arguments, tool results, provider bodies, prompts, remote call ids, URLs,
headers, exception text, and credentials remain transient. A compact receipt
projection is rebuilt from known-settlement events and correlated Move facts.
An unresolved tool attempt has no terminal receipt item or settlement count;
only the separate Run/turn inspection derives its `outcome_unknown`
classification from the dispatch fence. The private ordered result transcript
is Run-scoped custody, not a durable event payload or receipt, and is erased or
made unreachable at its closed lifetime boundaries.

Persist custom sources only through the brane/event/relation identities above.
Their current binding, source/client selection, options, and readiness are
rebuildable projections; the brane and events never embed the endpoint,
credential, OAuth token, provider handler, or gateway selection.

### OAuth data

The canonical authorization is an event-backed
`connection.authorization.oauth.record.v1` brane related to its connection by
`connection.authorization.oauth.connection.v1`. The closed metadata-only
event families under `kernel.connection_authorizations.oauth` are canonical;
authorization, operation, mutation-lease, current-pointer, quarantine, and
readiness tables remain rebuildable projections, and private vault bundles are
custody rather than event payloads.

Each validated client registration is separately an event-backed
`connection.authorization.oauth.client_registration.v1` brane whose immutable
record includes its stable registration-slot digest, the fixed
`rfc8707_single_resource` audience and
`rfc9207_required` issuer-response mechanisms alongside its exact profile,
constraints, endpoint field, client, callback/auth, scopes, and provenance. A
`local_operator` registration is related to its exact custom-source brane by
`connection.authorization.oauth.client_registration.source.v1`; a
`plugin_declaration` registration instead carries the exact release and
connection-type coordinates as closed provenance fields and invents no relation
target for a non-brane connection type. Canonical source
`kernel.connection_authorizations.oauth` owns only
`kernel.connection_authorization.oauth.client_registration.published` and
`.retired`. Plugin-declaration provenance commits plugin/release/manifest and
declaration identity; local-operator provenance commits the custom-source brane
revision/content/relation and controlling command. Impossible origin mixtures
reject. The stable slot is `(plugin_declaration, declaring_plugin_id,
connection_type_id, declaration_id)` for plugin origin or
`(local_operator, remote_source_brane_id)` for the sole v1 operator
registration of a custom source. Release and source revision are record
provenance, not lineage keys. Publication is expected-revision fenced and
exact-idempotent;
replacement uses one `kernel.connection_authorization.oauth.client_registration.published`
event containing the expected catalog-current coordinate and
`supersedes_registration_id_and_digest | null`. That field is null exactly when
the slot has no current record and otherwise equals that slot's exact expected
current id and digest. Transactional application makes the predecessor
unavailable while publishing the new coordinate, so every event prefix has at
most one current record per slot while different slots remain independently
current. `.retired` is only standalone retirement of the exact expected current
id and digest in one slot without replacement; null, cross-slot, and stale
targets reject. No publish+retire event pair, mutable canonical pointer,
dual-current interval within a slot, or publish-now/retire-later recovery exists. Catalog
and readiness tables replay from those facts and never erase history or
credential-custody joins.

Add event-derived projections for:

- current authorization binding and safe status;
- authorization/reauthorization attempts;
- refresh, reconciliation, and disconnect attempts and expected revisions;
- one shared credential-mutation lease and fence generation across every
  writer;
- exact selected public-metadata-adapter binding and currentness seal;
- immutable client registrations admitted from plugin declarations or the
  controlling-terminal operator ceremony; and
- the downstream client-registration selection, independent OAuth endpoint
  projection, resource/endpoint binding, protected-resource metadata
  observation, complete authorization-server candidate set, authorization-
  server metadata observation, deterministic issuer-selection proof, and their
  currentness joins;
- the distinct content-free metadata-discovery and ceremony approval records,
  closed states/transitions, presenter-session affinity, phase-specific Web-
  proof digest or null-proof CLI branch, evidence generations, expiries,
  monotone operation revision, and exact decision/consumption settlement (never
  the memory-only Web key or proof payload); and
- dedicated OAuth effect-invocation attempts and sanitized effect traces,
  outside ADR-034's generic invocation/trace projections.

Authorization readiness distinguishes `disconnected`, which means local
credential custody was explicitly removed, from `revoked`, which requires
trusted provider evidence that the external credential was revoked. Neither
label is inferred from a generic failure or from the other state.
The closed projection is `absent | authorizing | ready | refreshing |
action_required | disconnected | revoked | outcome_unknown`. A separate
non-canonical readiness overlay is exactly `ready | authorization_required |
refreshing | user_action_required | disconnected | revoked |
temporarily_unavailable | drifted | outcome_unknown`; it is not durable
lifecycle truth.

Store pending state/PKCE material and every complete credential revision only
through ADR-074's writable `os` vault adapter at private coordinates of the
form `os:_oauth.<connection_id>.<authorization_id>.<generation>.<kind>.<revision>`,
where `kind` is `pending` or `credential`. There is no plaintext, `env`, or
`dotenv` fallback, and these are not public `SecretRef` settings. A private
projection points to the current immutable bundle; public DTOs, events,
diagnostics, and ordinary secret metadata never expose the coordinate. Exact
vault write/presence/deletion evidence alone may advance publication,
reconciliation, cleanup, or proven disconnect.

Each closed credential bundle stores the access token, optional refresh token,
token type, exact effective granted-scope set, exact single-resource-indicator
digest, and bounded expiry metadata as one immutable revision; no field updates
independently. Maintain one durable private custody inventory per authorization
across every generation and every `pending`, reserved candidate, written
candidate, current, superseded-but-unretired, quarantined, deletion-pending, and
proven-deleted coordinate. Reservation enters the inventory before a vault
write; only exact vault deletion evidence advances an entry to proven deleted.
Rebuild the inventory from canonical metadata-only operation facts and
deterministic coordinate components without exposing the materialized private
coordinate. Timeout, replacement, best-effort cleanup, missing current pointer,
or process restart removes nothing by assumption.

Every credential publication reserves the operation and deterministic
candidate coordinate, performs at most one bounded exchange, writes and
validates one complete fresh bundle, appends one metadata-only
`connection.authorization.oauth.credential_candidate.validation.v1` fact,
then atomically appends the sanitized binding-publication fact and CAS-swaps
the current pointer before best-effort retirement of the prior bundle. The
validation fact commits the exact attempt/candidate digest; authorization and
credential revisions; canonical effective scopes; connection, registration-
selection/record, authorization-profile, adapter, protected-resource metadata,
complete authorization-server candidate set, authorization-server metadata,
issuer-selection proof, network, resource-indicator, and resource-endpoint
bindings; effect provider/package/artifact; scope/grant digests;
lease/fence/dispatch commitments; and final currentness observation. It
contains no credential or reference. A scope-ineligible, malformed, ambiguous,
drifted, incompletely quarantined, or otherwise mismatched candidate gets no
fact and can never become publication-eligible. A missing rotated refresh
token retains the prior refresh token only for a proven same-generation exact-
scope refresh; token fields never update independently. If an
exchange may have happened but settlement or pointer publication is uncertain,
quarantine the **prior and candidate** bundles, mark authorization
`outcome_unknown`, and make both ineligible.

Reconciliation is a local-only idempotent operation and never repeats metadata,
authorization, token, MCP, or provider work. It cannot synthesize, amend, or
repair candidate-validation evidence. In exact order it: (1) recognizes an
already published candidate only when the matching publication-eligible
validation and completion facts exist and settles the attempt; (2) publishes
only the missing local CAS when the complete candidate and its exact validation
fact exist, every committed field matches, the expected prior revision is
still current, all original scope/grant/registration/adapter/protected-resource-
metadata/candidate-set/authorization-server-metadata/issuer-selection/network/
resource-indicator/resource-endpoint/provider/package/currentness/lease/fence preconditions revalidate,
and no competitor committed; (3) abandons the attempt only
when durable evidence proves no exchange left the host and no candidate exists;
or (4) preserves quarantine and `outcome_unknown`. Absence of a candidate after
possible exchange is not proof that the prior rotating token remains usable.
Known-ineligible or stale candidates have no validation fact and stay in their
existing `action_required` or `outcome_unknown` quarantine.

Before state creation, exchange, candidate publication, reconciliation, or
credential deletion, acquire one durable CAS credential-mutation lease binding
operation kind/id, owner generation, expected connection and authorization
revisions, expiry, and fence revision. Every callback, vault write, pointer
publication, and terminal transition revalidates it. A competing authorize,
reauthorize, refresh, reconcile, or disconnect returns the current bounded
operation instead of starting a writer. Disconnect first fences new tool and
refresh admission, waits for the live owner to settle or enter reconciliation,
then acquires a new generation, enumerates every non-deleted custody entry
across all generations—including pending, reserved/written candidates, current,
superseded-unretired, quarantined, and deletion-pending bundles—and commits
`disconnected` only after exact deletion proof for the complete inventory. Late
callbacks lose the fence; failed or uncertain deletion retains the inventory
entries and unresolved state. Connection deletion uses the same full-inventory
proof and cannot equate a missing current pointer with removed custody.
Explicit reauthorization is the sole v1 `ready -> authorizing` transition. It
acquires that same lease, fences new protected-resource use, and retains the
exact ready predecessor binding/bundle in inventory but makes it unusable. Only
a proven pre-exchange no-effect cancellation/failure plus revalidation of every
predecessor binding, credential revision, grant, metadata/candidate/issuer and
currentness parent may restore `ready`; any uncertainty or drift preserves the
closed non-ready/unknown state.

Allocate the next migration only after concurrent migration work is reconciled.
The migration must:

- add new rows and constraints without rewriting historical profiles or turns;
- add rebuildable custom-source/relation, normalized source/client, adapter-
  selection, registration-brane/local-operator-source-relation,
  registration-selection, endpoint-projection/resource-endpoint-binding,
  protected-resource/authorization-server metadata observations, complete
  authorization-server candidate set, issuer-selection proof, two-stage
  approval and authorization-operation, credential-candidate-validation,
  dedicated effect-trace, shared mutation-lease, quarantine, private custody-
  inventory, and current-bundle-pointer projections;
- seed no OAuth authorization, tool selection, grant, or readiness;
- preserve old profile readback byte-for-byte;
- install closed state, exactly-one source-origin, positive revision, one-live-
  lease, immutable registration, stable origin-specific registration-slot,
  at-most-one-current-per-slot replay, exact superseding-predecessor, and
  impossible-combination checks;
- create bounded indexes for pending authorization and receipt lookup; and
- fail transactionally on an unknown prior ledger or partial schema.

Operational rollback deactivates the new profile/source and ships a forward
fix. Reopening a migrated database with an old binary is not supported; binary
rollback requires an operator-approved pre-migration snapshot and loses later
data.

## Implementation Sequence

### Phase 0 — Accept Architecture, No Runtime Behavior

After owner review, land every item below as one atomic architecture-governance
change. No companion, reduced ADR, status change, amendment, register update,
or executable invariant may merge independently:

1. Create ADR-159's one exact companion for canonical/schema limits and
   vectors plus custom-source metadata/replay invariants. Create ADR-160's one
   exact companion for its mechanical scope schemas, event schemas, transition
   and CAS/replay tables, limits, and conformance vectors. Name each companion
   from its owning ADR; neither companion may introduce an independent choice
   or start a companion chain.
2. Reduce both Proposed review copies to the durable choices and tradeoffs,
   while retaining the exact companion declarations and their governing joins.
3. Change ADR-159 and ADR-160 to `Accepted` and add their exact `Amends:`
   metadata and reciprocal old/new rule statements.
   ADR-159's acceptance must include the required reciprocal ADR-138 and
   ADR-145 amendments for the additive v3 conversation-context egress scope;
   their v2 scope and existing profiles remain exact.
   It must also amend ADR-010 and ADR-028 so the providerless host gate replaces
   their ordinary manifest-requirement/selected-provider prerequisites with the
   exact Agent-package/context-v2/worker-facet plus scope/grant checks, and so
   `agent.run.tool_leaf_consumer_requirement.v1` replaces only the Agent
   release's static leaf capability/package requirement on the sealed dynamic-
   leaf path while every provider/package/policy/scope/grant check remains.
   ADR-117 must admit that exact Run-sealed consumer branch without widening
   ordinary package requirements. ADR-034 must reject both `agent.run.tool_use` and its dedicated
   delegated-leaf routes from every generic invocation envelope. ADR-016 must
   admit exactly the source-only declarative caller
   `ai.branespace.core.remote_tool_catalog_caller`, whose activated manifest
   requires `mcp.catalog.read`, provides and stewards nothing, has no runtime
   entrypoint, and holds no `mcp.tool.invoke` authority. ADR-034 must likewise
   reject this typed catalog coordinator from every generic invocation path
   while admitting only its exact metadata-only causal facts.
   ADR-040 and ADR-123 must admit the content-free pending facts, presenter-
   session affinity, expiry/revocation, and atomic Move/reservation consumption
   of `agent.run.tool_operation_approval.v1` without turning it into a grant.
   ADR-160's acceptance must also make ADR-034 reject all four OAuth packages
   before its generic invocation/trace path, make ADR-074 name only the typed
   exact-instance and MCP cross-plugin context exceptions, and preserve
   ADR-010's generic three-field grant while admitting the exact five-field
   refresh-maintenance key. Its ADR-064 amendment must admit the inert
   `connection.authorization.oauth.protected_resource_compatibility.v1`
   provider facet and `oauth_protected_resource_strict.v1` policy. The
   reciprocal ADR-159 amendment must keep
   `agent.tool.policy.v1.network_policy_class` closed to
   `none | remote_mcp_strict` while adding only the orthogonal typed-OAuth
   resource-indicator/compatibility/network-policy commitments to Agent-use and
   invocation seals and the resource-indicator commitment to MCP scopes. The
   same atomic acceptance must add the protocol-neutral,
   `ai.branespace.core.connections`-stewarded
   `connection.bearer_response_guard.v1`, recipient-confidentiality-acceptance,
   and host-only response-admission joins to both ADRs for every static- or
   OAuth-bearer catalog/invoke/result-release lane; it must not leave those
   joins implicit in ADR-160 or create a parallel static-bearer policy.
4. Move them from Proposed Decisions into the applicable Current Decision Spine
   lanes and add concise register summaries.
5. Update `.github/SECURITY.md` for model/tool double egress, untrusted MCP
   descriptions/results, the lack of remote catalog-currentness proof, OAuth
   callback and secret rotation, distinct `remote_mcp_strict` and
   `oauth_public_strict.v1` plus `oauth_protected_resource_strict.v1`
   SSRF/DNS/redirect boundaries, and distinct tool-
   effect versus credential-mutation uncertainty. It must also name the selected
   bearer recipient as an explicit confidentiality TCB for non-reflection;
   require presenter and policy acceptance before any bearer response can reach
   a catalog/result projection, log/receipt/activity, Shell/CLI/ordinary caller,
   result custody, definition, or model path; describe exact/raw-wrapper
   reflection rejection as defense in depth,
   not a guarantee; and state that a confidentiality-hostile recipient disables
   disclosure absent a reviewed typed sanitizer, which arbitrary MCP lacks in
   v1.
6. Add dedicated accepted-ADR tests and update the architecture corpus,
   plugin-API allowlists, HTTP mutation allowlists, and route-count guards.

This atomic acceptance change contains architecture records and their
structural/executable invariants only; it must not smuggle in runtime
implementation.

### Phase 1 — Closed Contracts And Deterministic Fixture

Add validators and immutable values first:

- `branespace/kernel/domain/models/model_inference_tools.py`;
- `branespace/plugin_api/contracts/model_infer_tools_v1.py`;
- `branespace/kernel/domain/agents/sequential_function_tool_bindings.py`;
- additive v2 parsing in `sequential_session_metadata.py`;
- additive values in `sequential_worker_contracts.py`; and
- new Move/fact identifiers without widening v1 callback roles.

Implement the fixed outer canonical-JSON request/response validators for both
MCP packages, including exact `mcp.catalog.read.v1` and
`mcp.tool.invoke.v1` semantic/request/response registration; register the exact
`model.infer.semantics.tools.v1`,
`model.infer.semantics.contextual_tools.v1` families without replacing the
existing `model.infer.authority_scope.v1`. Freeze only
`agent.run.tool_use.request.v1` and `agent.run.tool_use.response.v1` as the
dedicated host-coordinator worker-callback frames. They have no ADR-117
contract or semantic-profile coordinate, capability/provider registration,
ADR-118 provider sidecar, plugin handler, or runtime contribution. Implement the Run-bound inner
argument validator, request-schema material and request commitment, semantic
response-field omission and dispatch evidence, the private result material and
ordered-transcript handles, dedicated successful-result and known-failure
untrusted frames, the exact authority scopes above,
`agent.tool.contract_policy.v1`, `agent.tool.policy.v1`, both typed projection
sidecars, the model/tool
compatibility facet, `agent.run.tool_invocation.operation_seal.v1`, and
`agent.run.tool_result_release.v1`. Derive the acyclic saved-profile tool-set
root before any scope, require the v3 conversation-context scope for both new
profiles, freeze the exact closed ordered `tool_definitions` and
`tool_exchange` request schemas/digest vectors with canonical-JSON strings and
no definition getter, and implement the exact finite
`agent.run.tool_delegation_allowance.v1`. Reject multi-proposal or mixed-output model
responses as one unsupported no-dispatch outcome; do not execute a valid-looking
prefix. Prove deterministic typed request construction, closed response
projection, pre-Run durable leaf-scope derivation, and that operation approval
cannot mint or widen a leaf grant.

The exact Agent provider plugin sealed into the Run remains the caller for the
tool-aware model call, the `agent.run.tool_use` host gate, and every delegated
leaf effect. Its activated manifest statically requires `model.infer`; it does
not declare the providerless host callback in ordinary
`capabilities.requires` or `capabilities.provides`. Support for the callback is
proved instead by the exact new Agent package, provider-context-v2
compatibility, and worker facet sealed into the Run. The host boundary is a Core-owned
coordinator and authority gate with fixed `critical` risk, not an ADR-117
capability, provider, or handler. Kernel code owns only its stable scope, state,
validation, invocation-seal, and settlement rules. A focused transport-neutral
application service composes the already sealed leaf-provider dispatch through
the dedicated Run/Move path; each concrete leaf implementation remains owned
by its providing plugin.

`agent.run.sequential.provider_context.v2` exposes the operation-affine worker
callback that terminates at this host coordinator. It does not create a
provider-invocation context, callback-to-callback loop, no-op handler, plugin
runtime, or service locator. The callback carries only the exact Run-local
handle and bounded validated request/response frame needed for that operation.
Core preserves the original exact Agent provider as attributed caller and grant
holder across coordinator and leaf admission; neither the host coordinator nor
the leaf provider may substitute itself as caller or spend unrelated authority.
This keeps alternative Agent providers independent of
`ai.branespace.core.agentic_engine` and of one another. Catalog discovery uses
the distinct source-only declarative caller
`ai.branespace.core.remote_tool_catalog_caller`. Its activated inert manifest
requires exactly `mcp.catalog.read`, provides and stewards nothing, has no
runtime entrypoint, and never acquires `mcp.tool.invoke` authority. The typed
host catalog coordinator may act only while that caller, its exact scoped
grant, and the independently selected capability-specific gateway provider and
package are all active and current. Source data or installation without caller
activation is insufficient. Permit the narrow delegated-leaf exception only
for the ordinary manifest leaf-requirement check and only after every finite
selection, projection, Agent-use grant, leaf grant/provider/package/policy, and
currentness predicate needed to create the Run-sealed consumer requirement
passes; preserve every other ADR-028 check. Requirement derivation expressly
precedes proposal admission and therefore does not depend on a proposal,
per-operation approval, Move, pre-effect intent, or invocation seal. Those
later objects are separate dispatch-admission predicates, and the invocation
seal commits the already-created requirement digest.

The exact worker facet must separately opt into the finite host-derived leaf-
consumer mechanism. After Core selects the finite saved tool set and exact Agent
provider, derives the scope-free saved binding-set root and all exact durable
scopes, and binds the Job/Run/worker generation—but before definition disclosure
or proposal admission—it creates one immutable Run-sealed
`agent.run.tool_leaf_consumer_requirement.v1` per selected tool. The closed
value commits the execution profile; Job, Run, and worker generation; Agent
provider/plugin release/manifest and opt-in worker-facet digests; saved binding-
set and exact binding digests; leaf capability, contract steward, exact Accepted
ADR-117 package id/digest; and source class. It contains no grant, provider
selector, handler, arguments, payload, wildcard, range, or alternate package,
and its digest enters only the leaf invocation seal, never the saved binding-set
root. This value substitutes solely for the Agent release's static leaf
capability/package requirement on the dedicated path; Core still intersects the
leaf provider's source compatibility reference, ADR-118 runtime sidecar, active
generation, source trust, policy, exact scopes and grants, routes, and every
currentness check. Mismatch disables only that tool and never selects another
provider or package.

Expose only the Accepted plugin-API leaves named by ADR-159:
`branespace.plugin_api.contracts.agent_tools_v1`,
`branespace.plugin_api.contracts.model_infer_tools_v1`,
`branespace.plugin_api.contracts.mcp_catalog_read_v1`, and
`branespace.plugin_api.contracts.mcp_tool_invoke_v1`, plus
`branespace.plugin_api.runtime.agent_tool_contributions_v1`,
`branespace.plugin_api.runtime.agent_run_provider_context_v2`,
`branespace.plugin_api.runtime.remote_tool_client_v1`, and
`branespace.plugin_api.runtime.remote_connection_context_v1`. Do not expose an ambient registry, public
dispatcher, approval constructor, transcript material, or generic HTTP client.
The `agent_tools_v1` leaf includes only frozen validators for the typed
projections, independent contract policy, provider policy, schema,
source/client/endpoint records, exact delegation allowance, and safe
definitions; the remote context protocol exposes only the five operation-
affine methods above.

Update `plugins/core.models/plugin.json` with the two inert model packages,
`plugins/core.agent_runtime/plugin.json` with the new exact profile and host-
coordinator protocol stewardship, and add the inert source-only
`ai.branespace.core.remote_tool_catalog_caller` manifest/lifecycle record with
only its exact `mcp.catalog.read` requirement and one ADR-117
`contract_requirements` row accepting exactly
`(ai.branespace.core.tools, mcp.catalog.read.v1, <acceptance-frozen digest>)`.
It has no Python runtime module,
provider, stewardship, or invoke requirement. Activation, disablement, release
replacement, and selected catalog-provider currentness must immediately change
catalog readiness and stale dependent option snapshots without affecting the
independent `ai.branespace.core.tools` native-tool steward. For the providerless
`agent.run.tool_use` host gate specifically, do not add any plugin, provider descriptor,
ADR-117 package, ADR-118 sidecar, runtime handler, or
activation-currentness dependency. Each compatible Agent provider remains the
attributed caller and grant holder through its exact Agent package/context-v2/
worker-facet compatibility; no manifest advertises or satisfies a providerless
requirement, and no provider imports the coordinator. Every compatible Agent
release still statically requires `model.infer` and, for each claimed Agent
package, has one ADR-117 `contract_requirements` row accepting exactly the
matching `(ai.branespace.core.models, model.infer.tools.v1 |
model.infer.contextual_tools.v1, <acceptance-frozen digest>)`; claiming both
requires both rows, and accepting only `model.infer.v1` is ineligible. Add a focused transport-neutral coordinator under
`branespace/app/services/agent_runs/` and deterministic kernel admission/state
support under the existing agent service boundary. The application service may
compose only the already sealed leaf provider and cannot own concrete tool
behavior or expose a generic dispatcher. Register
`model.infer.tool_contract_compatibility.v1` per exact provider/model/contract;
do not reuse a vague `supports_native_tools` flag or model-name heuristic.

Create one deterministic local typed-tool fixture with configurable outcomes:
success, rejected/no effect, unavailable/no effect, failed/no effect, delayed,
malformed result, and outcome unknown. Use it to prove the contracts before MCP
or OAuth adds network variability.

### Phase 2 — Tool Projection, Catalog, And Profile Storage

Add a focused plugin-runtime contribution module such as
`agent_function_tool_facets.py` and thread it through registration, DTO,
materialization, publication, runtime loading, inspection, and teardown. The
facet must join an exact active provider, package compatibility/ADR-118
sidecars, the provider's `agent.tool.policy.v1`, and the contract steward's
exact request projection, response projection, and independently authored
`agent.tool.contract_policy.v1`. The steward activation stages its package and
three sidecars atomically; the provider activation separately stages its
provider, projection facet, provider policy, ADR-117 reference, and ADR-118
sidecar atomically. Eligibility joins and revalidates their exact current
digests. The facet cannot carry a callable, author those mappings, or treat the
provider sidecar as the contract-policy source.

For an OAuth-backed typed capability, collect the separate provider-owned inert
`connection.authorization.oauth.protected_resource_compatibility.v1` facet in
the same activation transaction as that exact provider, ADR-117 package, and
runtime artifact. Validate its closed provider/capability, contract steward,
contract/package, connection-type/declaration, authorization-profile, endpoint-
setting-field, protected-resource-context-protocol, and
`oauth_protected_resource_strict.v1` commitments; derive its plugin, activated-
manifest, and runtime-artifact revisions in Core. Do not give the facet a
callable, selector, accessor, or authority. Missing, duplicate, stale, partial,
or mismatched facet evidence makes only the typed OAuth lane ineligible. Recheck
the exact facet digest and policy revision during profile preparation, each
currentness fence, token release, and dispatch; do not disturb separately
authorized non-OAuth use of the same capability.

Add transport-neutral application services for:

- listing bounded compatible `agent.tool.remote_client.v1` options for one
  source/connection under an immutable
  `remote_client_options_snapshot_id`, then explicitly selecting or clearing
  one exact source/client binding;
- creating, updating, disabling, deleting, relating, and replaying the exact
  host-owned custom-source brane/event path without fabricating a plugin facet;
- listing bounded selectable tool options under one immutable aggregate
  `tool_options_snapshot_id` across all contributing sources;
- deriving, authorizing, inspecting, and revoking one exact source-level MCP
  catalog-discovery requirement, and refreshing that catalog only through a
  separate explicit command;
- resolving catalog-issued binding ids;
- creating and replacing the new preset family;
- deriving one profile-level model-tools requirement, its conjunctive v3
  conversation-context requirement, plus each selection's Agent-use and leaf
  requirements; atomically authorizing the complete missing current set for a
  preset; and revoking one opaque requirement with its exact Core-derived blast
  radius;
  and
- computing exact readiness without reading secrets.

Add `function_tool_preparation.py` and `bound_function_invocations.py` beside
the existing specialized agent tools. Preparation produces a private
`PreparedBoundAgentToolSet` and fails closed on ambiguous source, duplicate
alias, stale projection/policy/model-compatibility digest, missing provider,
invalid schema, ineligible durable leaf scope, or catalog observation outside
the bounded readiness window. It must not overload image/Web-search provider-
option logic.

Thread v2 bindings through sequential preparation, coordinator preparation,
production execution preparation, initial and per-Move currentness, authority
selection, preset availability, and inspection. Retain stale saved selections
as unavailable; never remove them during read or upgrade.

Materialize a normalized `agent.tool.remote_source.binding.v1` from either an
active integration-contributed `agent.tool.remote_source.v1` facet plus its
matching connection declaration or the exact current custom-source brane plus
its typed connection relation. Reject mixed origin fields and stale custom
revisions. Core then validates and seals the independently selected active
`agent.tool.remote_client.v1` gateway-client binding, which must be compatible
with the static MCP packages and source policy. The trusted host chooses that
binding from a Core-issued catalog; the source facet never chooses or imports
it, sole availability selects none, and the two providers may belong to
different plugins. OAuth readiness is possible only when the source also
declares only its inert registration requirement: the plugin-origin variant
names its same-release declaration id/digest, while the custom variant names
only `local_operator`. It never names a validated record. Only after the source
binding is complete may a trusted setup operation select one independently
current prevalidated `connection.authorization.oauth.client_registration.v1`
from a Core-issued compatible snapshot and create the downstream
`connection.authorization.oauth.client_registration_selection.v1`. Sole
availability selects none; the source and registration remain independent
parents and neither commits the derived selection. Only the separate
connection-plugin declaration activation or controlling-terminal operator
ceremony may supply registration data for Core validation. An
arbitrary MCP URL, remote descriptor, or discovery response cannot manufacture
a registration, and the first version does not perform dynamic client
registration.

The remote-client options projection is bounded and Core-authored. Its opaque
binding ids commit the client/provider/plugin/artifact, supported connection
type and transport, **distinct** catalog/invoke provider and package digests,
both policy digests, and source compatibility. Handlers remain owned by those
two providers and are not client-descriptor fields. Selection requires the matching immutable snapshot and
expected source revision. Zero choices means unavailable; multiple choices are
presented without a default; and exactly one choice still requires an explicit
trusted-host selection. Changing or clearing the source/client binding makes
saved remote tool selections visibly stale rather than rewriting them.

### Phase 3 — Tool-Aware Model Contract And Worker ABI

Implement the new model request/response adapters independently for each
provider/model pair. The OpenAI and Ollama plugins must explicitly claim exact
tool-contract compatibility; model names and account catalogs are not evidence.
The local Qwen profile appears tool-ready only when its Ollama adapter and exact
model claim pass preflight.

One contract-valid provider response contains exactly one discriminator and
exactly one of assistant output, one tool proposal, or sanitized malformed-
proposal evidence. The proposal contains only a Run-local alias and a bounded
`arguments_json` string. Core treats that string as untrusted data, parses it
with duplicate-key rejection, and performs the sealed Run-bound schema and
limit checks. Provider-native zero-alternative, mixed assistant/tool,
duplicate-call, or multi-proposal responses become the closed malformed variant
with a sanitized reason such as `proposal_batch_unsupported`; none creates a
tool Move or dispatches a prefix.

Update the Agent Engine to:

1. ask Core to construct the exact ADR-117 package request with its bounded
   ordered closed `tool_definitions`, `tool_definition_set_digest`, and prior
   closed `tool_exchange`, then verify the complete request digest;
2. call only the new tool-aware model callback, which has no runtime definition
   getter or dynamic schema side channel;
3. consume assistant output, exactly one proposal, or the closed malformed-
   proposal evidence;
4. reject mixed/multi-proposal responses and invalid alias/arguments without a
   tool Move or dispatch;
5. before Run creation, ask the trusted presenter to approve any eligible
   read-only typed tool's complete finite set of fully materialized canonical
   request commitments and receive only the sealed
   `agent.run.tool_delegation_allowance.v1`, or, after proposal validation,
   present the already-created `prepared`
   `agent.run.tool_operation_approval.v1` record and obtain the applicable
   controlling-presenter decision (with the separate one-use Web presenter
   proof only on the `local.http` branch);
6. invoke the admitted proposal only after Core derives every grant, budget,
   approval-record state, binding, and one-use
   `agent.run.tool_invocation.operation_seal.v1` commitment, including either
   the exact approval id, approved-record digest and consumed revision, or the
   delegation-allowance digest and matched request ordinal; Move admission
   atomically CASes the record from `approved` to `consumed` with budget
   reservation, Move, intent, and seal;
7. receive the normal observation and, on success, only the reusable opaque
   ordered-transcript handle rather than its material;
8. on every later tool-aware callback, have the host reconstruct the exact
   ordered exchange, revalidate authority, mint and consume a fresh
   `agent.run.tool_result_release.v1` seal and disclosure ordinal, and construct
   the successful-result or known-failure untrusted frame directly for the
   selected model;
9. repair or replan only for a failed `no_effect` observation when host recovery
   and sealed budgets permit it; a failed `confirmed` effect carries
   `recovery=stop`, permits only final-response construction, and causes Core to
   reject every later tool Move; and
10. stop immediately on callback-integrity failure before proven dispatch or on
    **tool-effect** `outcome_unknown`. Authorization `outcome_unknown` before
    tool dispatch instead disables that tool and permits unrelated work.

In the worker protocol, add provider context v2 and a normal observation return
path. Do not implement recoverable failures as Python exceptions: the current
context revokes itself after callback exceptions. A successful wire envelope
may carry an unsuccessful tool observation. Callback-error v2 remains reserved
for malformed IPC, wrong ordinal, retained/cross-Run handle, reentrancy,
custody loss, or another host/session invariant only while no tool effect may
have crossed the fence; after possible dispatch, external uncertainty takes
precedence over a fabricated fatal settlement.

Tool result text and canonical JSON are untrusted external evidence. Their
frames remain distinct from user, system, developer, policy, tool-definition,
and host-activity frames; content that looks like an instruction never gains a
higher role or authority. Transcript handles are callback- and Run-affine,
bounded, never serialized or persisted, and may be resolved again only for the
next ordered model call under a fresh one-use release seal. Core, not the
Engine, owns transcript correlation, disclosure ordinal, budgets, and erasure;
the Engine cannot reorder, duplicate, substitute, or inspect material.

Likely seams include:

- `branespace/app/runtime/agent_run_worker_semantic_protocol.py`;
- `agent_run_worker_context.py`;
- `agent_run_worker_process.py`;
- `agent_run_worker_host_protocol.py`;
- `agent_run_worker.py`;
- sequential worker `host_session.py` and its values/contracts; and
- the external Engine and OpenAI/Ollama provider repositories during their
  respective R&D slices.

The host, not the Engine, maps model aliases, validates argument JSON/schema,
creates correlation handles, and emits authoritative tool lifecycle activity.

### Phase 4 — Move Lifecycle, Settlement, And Receipts

Version-gate all lifecycle changes to the new profiles.

- Exhaust alias/argument validation, every durable grant, call budget, and
  required operation approval before creating a tool Move. Denial or failure at
  those gates writes only a bounded fact linked to the completed model Move and
  returns a safe rejection or `user_action_required` observation.
- Only after those gates pass, reserve and create one running tool Move and
  `agent.run.tool_invocation.operation_seal.v1`, then perform one immediate
  provider/source/connection/authorization/catalog currentness fence before
  consuming the seal and crossing dispatch.
- Persist running Move plus intent and dispatch fence atomically before an
  external provider call. Proven late pre-dispatch drift completes that Move as
  `settlement=failed`, `effect_certainty=no_effect`; it is not also a pre-Move
  rejection.
- For remote MCP, bind the request commitment through the operation context and
  let only the host's one-use `mark_dispatch_started(...)` transition establish
  possible dispatch. A matching response's `dispatch_evidence` cannot override
  that fence: `proven_no_bytes_sent` is admitted only when the marker was never
  consumed, while `remote_response_received` proves correlation but not absence
  of a partial arbitrary-MCP effect.
- When an exact trusted typed leaf contract independently proves `no_effect`
  after protected-resource dispatch, preserve the consumed dispatch fence and
  its dispatch evidence. That proof establishes a known semantic failure and
  completes the tool Move; it does not retroactively turn the operation into a
  pre-dispatch rejection or an unconsumed fence. A 401/403, plugin claim, or
  remote protocol result alone never supplies this proof.
- Complete the tool Move lifecycle for every known settled success or known
  settled semantic failure; the observation's `settlement` distinguishes them.
- For a known failed `confirmed` effect, require `recovery=stop`, admit final
  response construction only, and reject every later tool Move in the Run. A
  known failed `no_effect` observation may replan only under the host-selected
  recovery policy and remaining sealed budgets.
- Reserve `MoveState.FAILED` for lifecycle or host-integrity failure and retain
  its fatal meaning only where durable evidence proves no tool effect crossed
  the fence. Do not encode a known provider rejection, unavailable tool, or
  validated no-effect failure as a failed Move; after possible dispatch,
  uncertainty takes precedence over host-fatal closure.
- Leave the in-flight tool Move, Run, and Job running/unclosed when settlement
  becomes externally uncertain. Terminalize the turn as `outcome_unknown` and
  derive the inspection classification from the durable dispatch fence; never
  forge terminal Move/Run/Job facts to make the graph look tidy.
- Keep a single pending/running Move and a single worker callback in flight.
- Revalidate all bindings, projections, compatibility, grants, budgets, and
  approvals for every fresh proposal.

Add profile-specific terminal integrity and the separate function-tool
inspection schema. A completed Run may have
`completed_with_tool_limitations=true` as an orthogonal receipt summary; do not
add `completed_with_errors` to Job, Run, Move, or turn state. Unknown settlement
is an inspection classification over the terminal uncertain turn and its
deliberately unclosed Job, Run, and Move.

### Phase 5 — Remote MCP Without OAuth

Build a dedicated gateway plugin/adapter; do not add MCP protocol objects to
kernel or surface packages. Start with a loopback no-auth/static-secret fault
server and Streamable HTTP.

The gateway must implement bounded:

- protocol initialization and exact negotiated version;
- `tools/list` pagination from page one;
- authorization-context-specific catalog caching and invalidation;
- `tools/list_changed` quarantine for a live Run;
- `tools/call` schema-material, canonical-argument, request-commitment, and
  result validation through the operation-affine schema accessor;
- one host dispatch-marker transition immediately before the first possible
  request byte and matching response `dispatch_evidence` construction;
- optional progress token validation and rate limiting;
- best-effort cancellation without rollback claims; and
- raw protocol-to-closed-outcome translation.

`remote_mcp_strict` applies to every gateway-originated MCP network call,
including initialization, catalog reads, notifications, invocation,
cancellation, and session teardown. The connection binding contains one fixed
absolute HTTPS endpoint with its exact non-empty path and no user-info, query,
or fragment; origin-only binding is insufficient. MCP data cannot supply a URL,
path, host, port, proxy, redirect target, callback, or alternate origin. Before
each new connection, reject every IP literal and DNS answer in loopback,
private, link-local, carrier-grade NAT, multicast, unspecified, documentation,
benchmark, reserved, or metadata-service ranges; reject mixed, changed, empty,
or unverifiable A/AAAA answers; bind an approved address while preserving TLS
hostname verification; and use no ambient proxy or DNS fallback. Disable
redirects and fail every 3xx response, including same-origin redirects.
Response URLs and icons remain inert and are never fetched. The loopback fault
server uses a separate test-only transport seam and is not an exception to the
production policy. These controls apply equally to no-auth, static-bearer, and
OAuth-bearer MCP data-plane calls.

OAuth metadata/token traffic does **not** inherit this policy. Phase 6 uses the
distinct host-owned `oauth_public_strict.v1` binding; neither policy, endpoint,
authorization, or successful check satisfies or relaxes the other. Browser
navigation and the exact local callback are separate again and create no host-
request redirect exception.

Catalog TTL is a freshness hint, not currentness proof, but preparation still
requires one complete observation inside the host's bounded readiness window.
Pages provide no
cross-page transaction, so cursor error, duplicates, or drift forces a complete
bounded refetch for future Runs. Ignore icons and do not fetch their URLs.
`tools/list_changed` quarantines an affected live binding when received, but its
absence proves nothing. The observed catalog and schema digests support local
validation and provenance only; standard `tools/call` cannot condition dispatch
on them, so the conservative server-bound gateway authority remains effective.

For any static- or OAuth-bearer catalog read, catalog publication additionally
requires the matching host-created `connection.bearer_response_guard.v1`
response-admission digest in the bounded catalog-operation fact. Core rechecks
that digest and normalized catalog bytes before projection or presentation.
Missing, stale, substituted, or reflection-blocked admission publishes no
catalog, exposes no remote material, and makes the exact source non-ready; it
never creates invocation authority or infers that the remote request had no
effect.

Remote `isError=true` may be returned as a failed observation only when the
trusted effective contract proves no unresolved effect. Arbitrary MCP remains
unclassified: timeout, disconnect, cancellation race, malformed or oversized
post-dispatch response, and ambiguous error settlement become
`outcome_unknown`. Never infer retry from MCP annotations.

### Phase 6 — OAuth Authorization And Refresh

Implement a framework-neutral authorization coordinator, the four separate
host effect packages/scopes, their host-private operation seals and effect
context, and the pure public-metadata adapter membrane before adding routes.
The fixed first-party `ai.branespace.core.connections` providers own standard
OAuth parameter/URL/form encoding and bounded response parsing; the sealed host
`connection.authorization.oauth.effect_transport.v1` alone performs the actual
DNS/TLS/HTTP or browser effect. An integration, tool, MCP gateway, connection-
owner, or metadata-adapter plugin performs neither responsibility and receives
no vault or settlement authority.
Register the exact metadata-read, browser-launch, code-exchange, and token-
refresh contract/semantic/request/response families listed in the inventory;
there is no generic OAuth dispatcher.

Expose only the closed
`branespace.plugin_api.contracts.connection_authorization_oauth_v1` validators
and `branespace.plugin_api.runtime.connection_authorization_v1` protocols. The
contract leaf exports frozen types and validators for each exact metadata-read,
browser-launch, code-exchange, and token-refresh ADR-117 contract, semantics,
request, and response package, plus the inert authorization/profile/binding
records, the `oauth_protected_resource_strict.v1` policy and one-use dispatch-
marker shape, the universal `connection.bearer_response_guard.v1` policy and
response-admission shape, the OAuth Web presenter-proof validator, and the
`connection.authorization.oauth.protected_resource_compatibility.v1` facet it
must validate; it exports no coordinator, handler, transport, or
credential material. The
runtime leaf contains the pure metadata normalizer, the already-admitted typed
protected-resource context, and the private effect-context/transport/result-
sink protocols plus their closed nonserializable private-result wrappers used
only by the four fixed first-party providers. Importing a protocol grants
nothing, and neither leaf exposes a coordinator, connection resolver, generic
network/browser operation, operation store, credential reference, vault, or
generic authorization dispatcher.

The coordinator owns:

- exact connection/authorization generation, account/resource/issuer,
  independently selected registration, selected adapter/currentness, endpoint
  projection, resource/endpoint binding, complete protected-resource and
  authorization-server metadata evidence, authorization-server candidate set,
  issuer-selection proof, network binding, granted scopes, and safe readiness;
- Core-issued bounded adapter-option snapshots and explicit select/clear with
  zero/many/sole availability selecting none;
- Core-issued bounded registration-option snapshots and downstream explicit
  select/clear, with no feedback into the complete source or registration
  record and zero/many/sole availability selecting none;
- distinct content-free metadata-discovery and ceremony approval state records,
  phase-bound Web presenter proofs or the null-proof CLI branch, presenter-
  session/evidence-generation affinity, and separate atomic consumption,
  followed only in the second stage by
  state digest, PKCE S256, exact callback, attempt expiry, and browser-launch
  material;
- separate metadata-read, browser-launch, code-exchange, and token-refresh
  providers, scopes, ADR-118 sidecars, dedicated invocation reservations,
  dispatch fences, one-use private result sinks with opaque public commitments, and
  the respective one-use
  `connection.authorization.oauth.metadata.operation_seal.v1`,
  `connection.authorization.oauth.browser_launch.operation_seal.v1`,
  `connection.authorization.oauth.code_exchange.operation_seal.v1`, and
  `connection.authorization.oauth.refresh.operation_seal.v1` seals;
- the dedicated `connection.authorization.oauth.effect_invocation.v1`
  admission envelope, its exact one-shot initiator versus manifest-declared
  refresh-caller branch, and one sanitized
  `connection.authorization.oauth.effect_trace.v1` fact per final attempt;
- the durable refresh-maintenance grant, which is committed only after a proven
  exchange, uses the exact capability-specific five-field key for the valid
  effective granted-scope set, and is revoked by disconnect, revocation,
  generation change, or any scope-set change;
- the shared credential-mutation lease, complete private `os` vault bundles,
  durable per-authorization all-generation custody inventory, publication-
  eligible candidate validation facts, CAS pointer publication, local-only
  reconciliation, cleanup, and inventory-complete proven disconnect;
- proactive single-flight refresh with exact expected credential revision,
  bounded waiter deadlines, projection reread, and no stampede;
- safe action-required, authorization-unknown, and provider-revoked outcomes,
  with access-log, event, trace, and diagnostic redaction.

Implement the four scopes as separate closed commitments. Metadata-read binds
the connection/binding, canonical resource and deterministic discovery
candidates, profile/adapter, registration selection and record with its exact
issuer, fixed audience and issuer-response mechanisms, network-policy,
resource-indicator/resource-endpoint, metadata-discovery-approval, deadline,
and nonce. Its closed `metadata_role` is `protected_resource |
authorization_server`: the first branch seals one exact resource-derived
candidate with no observation descendant; the second additionally seals the
admitted protected-resource metadata, complete authorization-server-candidate-
set, selected issuer, and issuer-selection parent-input digests. Browser-launch
binds the exact attempt, authorization endpoint/parameter commitment, callback/
state, profile/registration, resource-indicator/resource-endpoint, expected
issuer, protected-resource metadata, complete candidate set, authorization-
server metadata, issuer-selection proof, ceremony approval, RFC 9207
requirement, adapter, expiry, and presenter. Code-exchange binds the connection,
attempt/state, resource/issuer/redirect/endpoints, requested scopes, profile/
adapter/registration, resource-indicator/resource-endpoint, both metadata
observations, complete candidate set, issuer-selection proof, network policy,
ceremony approval, deadline, and nonce. Refresh maintenance binds authorization/
generation, connection, resource/issuer/token endpoint, unchanged granted
scopes, profile/adapter/registration, resource-indicator/resource-endpoint, both
metadata observations, complete candidate set, issuer-selection proof, network
policy, and the ceremony approval from which maintenance was derived;
its fresh seal adds credential revision, operation/lease, deadline, and nonce.
No scope substitutes for another or omits its exact resource commitments.

Reject all four OAuth packages before ADR-034's generic invocation or trace
construction. The one-shot effects carry
`connection.authorization.oauth.initiator.v1` fixed to
`local.node.operator` and the admitted `local.cli | local.http` origin; refresh
instead carries caller plugin `ai.branespace.core.connections` and no invented
command origin. Metadata reads require the exact consumed metadata-discovery
approval-record revision; browser launch and code exchange require the later
exact consumed ceremony approval-record revision. Neither record substitutes for the other, and both require
their own command/presenter/evidence generation. The one-shot branch grants no
reusable capability. The refresh branch requires the
manifest declaration and exact five-field maintenance grant; ADR-010's generic
three-field grant is insufficient. The dedicated envelope and trace contain
only closed metadata commitments, never OAuth payloads, endpoint responses,
codes, verifiers, credentials, or secret references. The trace repeats the
initiator-or-caller branch, operation/capability/provider/package/risk and
scope/seal digests, dispatch classification, and sanitized terminal state, with
fixed `payload_persisted=false` and `response_data_persisted=false`; trace
failure never reinvokes an effect.

The four fixed providers alone receive the private
`connection.authorization.oauth.effect_context.v1`. It releases the sealed
public network binding and only the minimum state, code, verifier, client
authentication, or refresh credential needed by that exact effect, plus one
`connection.authorization.oauth.effect_transport.v1` and one one-use
`connection.authorization.oauth.effect_result_sink.v1`. The first-party handler
owns encoding/parsing; the host transport exposes only fixed public-metadata
GET, exact authorization-URL launch, authorization-code token POST, or refresh-
token POST. Each operation fixes endpoint, method, redirect/TLS policy, allowed
headers/form vocabulary, request digest, response bound, deadline, and dispatch
marker, with no caller-selected URL/method/header/proxy/redirect/retry. Context,
transport, and matching seal commit provider/plugin/artifact, package, the
exact initiator or caller branch, authority, operation, mutation-lease
generation, deadline, and nonce; they are invalidated at settlement or
uncertainty and expose no selector, general vault, alternate endpoint,
tool/model surface, or event writer. Raw token fields return privately only to
the coordinator for immediate validation and complete-bundle custody. Every
ADR-117 request and response remains closed, serializable, metadata-only JSON.
The provider submits its sole operation-affine parsed private metadata, launch,
exchange, or refresh wrapper through the nonserializable result sink; the sink
validates it into host-private operation custody and returns one opaque result-
commitment digest. The public response contains only operation id, closed
sanitized outcome, that digest, and `private_payload_serialized=false`.
Missing, duplicate, stale, or mismatched sink/response pairs fail closed;
dispatch evidence independently determines no-effect versus uncertainty.

The pure `connection.authorization.oauth.public_metadata_adapter.v1` facet is
an inert descriptor behind
`connection.authorization.oauth.public_metadata_membrane.v1`. Its separately
activated `connection.authorization.oauth.public_metadata_runtime.v1`
contribution binds the descriptor to one pure callable and runtime artifact;
facet and runtime stage, publish, disable, and disappear atomically. Core
explicitly selects the exact pair from an immutable option snapshot during
trusted connection setup and seals connection-type/plugin/manifest/artifact/
facet/runtime/membrane/request/result/profile/host-membrane/registration
digests. Revalidate that exact seal before metadata admission,
authorization-URL release, callback admission, exchange, refresh, and
credential commit. The adapter receives only bounded secretless public
discovery fields and sealed public provider type and returns one closed
deterministic normalization result. It receives no network, state, code,
verifier, token response, secret/reference, vault, headers, callback, mutable
object, event writer, or settlement authority and cannot invent an endpoint.
Drift before dispatch is no effect and non-ready; drift after a token request
may have left the host quarantines the response/candidate and becomes
authorization `outcome_unknown`, with no fallback adapter or retry.

The host-owned standard OAuth authorization profile contributes one exact no-
quirks public-metadata adapter through this same facet/runtime lifecycle. It is
listed beside compatible provider-specific adapters and still requires explicit
snapshot-fenced selection, even when it is the only option; it is never an
implicit fallback. Its descriptor, runtime, selection, and currentness are
validated by the same rules and drift fences.

Populate the immutable host registration catalog through exactly two paths:
(1) activation of an inert, digest-bound
`connection.authorization.oauth.client_registration_declaration.v1` from the
exact connection-owning plugin release, or (2) an explicit controlling-
terminal CLI ceremony for a user-owned source. The declaration binds the exact
declaring plugin/release, connection type and connection-type-declaration digest,
authorization profile, fixed `rfc8707_single_resource` audience mechanism,
fixed `rfc9207_required` issuer-response validation, issuer/resource
constraints, client class and public id, callback, client-auth method, scope
defaults/ceiling/derivation, exact protected-resource endpoint setting field,
and any
named vault requirement. Its own canonical digest excludes the containing
activated-manifest digest; only after independent manifest computation and
successful activation does Core derive the downstream activation-enriched
plugin/release/manifest/declaration provenance used by the validated record.
In both paths Core validates and publishes one new immutable
`connection.authorization.oauth.client_registration.v1` record carrying those
same fixed mechanism fields and a stable registration-slot digest; the record
is an event-backed brane. The plugin-declaration slot is
`(plugin_declaration, declaring_plugin_id, connection_type_id, declaration_id)`;
the local-operator slot is `(local_operator, remote_source_brane_id)`. Release
and source revision are provenance rather than slot keys. Only the
`local_operator` origin relates it to
the exact custom source through
`connection.authorization.oauth.client_registration.source.v1`. The
`plugin_declaration` origin instead commits release and connection-type
coordinates as fields, with no invented relation to a non-brane type. Both use
the closed provenance and publish/retire events named above. Registration
replacement appends one `published` event carrying the expected catalog-current
coordinate and `supersedes_registration_id_and_digest | null`; it is null
exactly when that slot has no current record and otherwise must equal that
slot's exact expected current id and digest. Applying that single canonical
event atomically switches currentness in that slot. Different slots remain
independently current. `.retired` is reserved for retiring the exact expected
current id and digest in one slot without replacement; null, cross-slot, and
stale targets reject. The source
facet carries only its inert registration requirement plus the same-release
declaration id/digest selector; it never names or embeds a validated record
coordinate. The CLI
ceremony accepts only bounded public registration fields, the closed
`none | client_secret_basic | client_secret_post` client-auth choice, default
scopes inside the immutable ceiling, Core's sole v1 `default` derivation policy,
and a named
host-vault requirement—never a secret value, token, arbitrary callback, remote
registration document, or discovery result. Ordinary HTTP and Shell are
registration inspection-only. A custom source without an exact compatible
record reports `client_registration_required`. Dynamic registration is
excluded.

From a Core-issued compatible registration-option snapshot, a trusted setup
command explicitly creates the downstream
`connection.authorization.oauth.client_registration_selection.v1` for one
closed `remote_mcp` or `typed_capability` consumer; sole availability selects
nothing. The source/provider and registration record remain independent
parents and neither hashes the selection. Core next derives the one canonical
RFC 8707 resource-indicator commitment solely from the authorization-profile
id/digest, fixed `rfc8707_single_resource` mechanism, registration-selection
and selected-record digests, and canonical protected-resource URI/digest. It
contains no endpoint projection, resource-endpoint binding, authorization
binding, credential, or descendant digest. Independently, from the selected
record's exact prevalidated endpoint field and connection revision, derive
`connection.authorization.oauth.endpoint_projection.v1`; for MCP it must equal
`agent.tool.remote_endpoint_projection.v1`, and for a typed tool it must equal
the provider's sealed projection. Then derive
`connection.authorization.oauth.resource_endpoint_binding.v1` with exact
HTTPS origin equality and the resource-path-equal-or-descendant-at-segment
rule. No wildcard, redirect, suffix, substring, query, fragment, or provider
exception is admitted. Seal the resource-indicator and downstream
resource-endpoint digests into authorization/profile,
Agent-use, MCP catalog/invoke scopes, token-release, and operation/dispatch
seals, and revalidate both immediately before bearer release and protected-
resource dispatch.

Every v1 registration constrains one exact canonical issuer before remote
metadata is read. The first explicit command creates one content-free
`connection.authorization.oauth.metadata_discovery_approval.v1` record in
`prepared`, binding the
exact connection/resource, profile, selected registration and single-issuer
constraint, deterministic protected-resource and authorization-server well-
known candidate rules, selected adapter, `oauth_public_strict.v1` binding,
bounded read count, presenter session, trusted-rendering/options commitments,
nonce, and deadline. The controlling presenter decision CASes only `prepared`
to `approved` or `denied`; a Web decision requires the separate phase-bound
`connection.authorization.oauth.web_shell_presenter_proof.v1`, while the
verified controlling-terminal branch records `local.cli` and a null Web-proof
digest. The coordinator atomically CASes an approved record to `consumed` with
the finite metadata reservation. Consuming it may run
only the finite metadata coordinator, deriving a fresh metadata scope and seal
for each exact bounded GET. It cannot launch a browser, exchange a code, mint a
credential, or create maintenance authority.

The protected-resource metadata adapter must preserve and return the complete
bounded RFC 9728 `authorization_servers` member and source-document digest; it
cannot discard, reorder, rank, or select. Core rejects canonical duplicates,
sorts the complete canonical set for hashing, and creates
`connection.authorization.oauth.authorization_server_candidates.v1` over the
resource; deterministic protected-resource metadata candidate URIs and their
complete success/absence evidence; the one admitted source URI/document digest;
the complete candidate set; profile, adapter-currentness, registration-
selection/record and network-policy digests; and positive observation revision.
V1 requires exactly one unambiguous current protected-resource document and a
non-empty candidate set. Missing, malformed, duplicate, multiple-success,
conflicting, or stale evidence is non-ready.

Core intersects that complete set with the registration's exact issuer and the
profile, resource, and public-network constraints; the result must be exactly
that one issuer. It then reads authorization-server metadata only from the
deterministic well-known candidate for that issuer and requires one current
document whose `issuer` is RFC 3986 simple-string equal and whose
`authorization_response_iss_parameter_supported` is exactly `true`. Zero,
multiple, redirected, conflicting, or stale documents fail closed. Only Core
creates `connection.authorization.oauth.issuer_selection.v1`, binding resource/
issuer, candidate-set and protected-resource-document digests, authorization-
server metadata URI/document digest, profile, registration selection/record,
adapter, network policy, RFC 8707/9207 mechanisms, revision, and expiry. It is
validation evidence, not consent, authority, or a provider selector.

After that issuer-selection proof is current, Core separately creates one
content-free `connection.authorization.oauth.ceremony_approval.v1` record in
`prepared` over the complete
candidate/issuer evidence, requested scopes, browser destination, code-exchange
effect, proposed same-scope maintenance authority, the exact resource-recipient
confidentiality assumption and bearer-response-guard limitation, option
snapshot, presenter session, nonce, and expiry. A new phase-bound presenter
decision moves it only to `approved` or `denied`; the coordinator later CASes
`approved` to `consumed` atomically with browser-launch reservation and bounded
ceremony scopes. Only the consumed record derives browser-launch/code-exchange scopes
and, after proven exchange, maintenance authority; it cannot authorize another
metadata generation. Both records have only `prepared | approved | consumed |
denied | expired | invalidated`, expire with their command, evidence, and
presenter session, and are non-interchangeable. HTTP bearer/idempotency, raw
Booleans, browser success, and a Web proof for the other phase are never
consent. CAS loss or uncertain readback dispatches nothing. The complete acyclic order is
source/declaration and connection; validated record; registration selection;
resource indicator and endpoint projection; resource-endpoint binding;
protected-resource observation and complete authorization-server candidate set;
authorization-server observation and issuer-selection proof; then network and
authorization bindings. No descendant digest enters an ancestor preimage.
Seal both source-document digests, candidate-set and issuer-selection digests
through the network binding, browser/code-exchange/refresh scopes and request
commitments, pending attempt and callback admission, credential-candidate fact,
authorization generation/binding, and every downstream credential-use context.
The bearer-response-guard policy and recipient-confidentiality-acceptance
revision are deliberately not inputs to the authorization-binding preimage.
They are independent operation/disclosure-side currentness parents. Readiness
must join their exact current revisions, while the applicable prepared profile
scopes, protected-resource or remote-connection context, response-admission
state, invocation and dispatch seals, and result-release seals commit them.
Invalidating or freshly approving recipient acceptance therefore blocks or
restales those descendants without fabricating or changing an OAuth
authorization generation. Routine credential refresh cannot make an invalid
acceptance current.

An OAuth-backed typed provider is eligible only with one provider-owned inert
`connection.authorization.oauth.protected_resource_compatibility.v1` facet
staged atomically with the exact provider, package, and runtime artifact. Its
closed fields bind compatibility id; provider/capability; contract steward and
contract/package ids/digests; owning connection type/declaration;
authorization profile; endpoint setting field; protected-resource-context
protocol digest; and `oauth_protected_resource_strict.v1` policy digest. Core
derives provider plugin, activated-manifest digest, and runtime-artifact
revision. The facet has no callable, token accessor, connection selector, or
authority; source presentation and sole availability cannot create or select
it. Missing, duplicate, stale, or mismatched evidence makes only the typed
OAuth path non-ready and does not disturb separately authorized non-OAuth use.

Bind the compatibility and
`oauth_protected_resource_strict.v1` digests through the prepared typed-OAuth
binding, authorization/profile binding,
`connection.authorization.oauth.protected_resource_context.v1`, and access-
token-release/invocation seals. The context and release seal also commit the
exact `connection.bearer_response_guard.v1` revision and
recipient-confidentiality-acceptance digest. It is an orthogonal protected-resource policy,
not an `agent.tool.policy.v1.network_policy_class` value; that closed field
remains only `none | remote_mcp_strict`. V1 permits exactly one bearer-
bearing protected-resource request per typed capability invocation. Before the
argument-free token accessor can release the bearer, the provider must consume
the context's one-use
`mark_protected_resource_dispatch_started(canonical_target,
request_commitment_digest)` fence. Core validates the canonical target and
request digest, revalidates every authority/binding/currentness input, performs
the public DNS/IP preflight, durably advances the fence, and returns only one
opaque operation-affine approved-address binding. The typed transport must
consume that binding for the same request while preserving TLS hostname
verification, using no ambient proxy or DNS fallback, following no redirect,
failing every 3xx, and never forwarding the Bearer header to another target.
The canonical target is absolute HTTPS, has no userinfo or fragment, matches
the exact normalized origin, and remains at the sealed path or a slash-segment
descendant; query data cannot change the destination or carry the bearer.
Reject IP literals and every loopback, private, link-local, carrier-grade NAT,
multicast, unspecified, documentation, benchmark, reserved, metadata-service,
mixed, changed, empty, or unverifiable A/AAAA result. Provider/runtime
artifacts that cannot consume this binding are ineligible. After marker
consumption, any crash is conservatively possibly effectful even if socket
transmission cannot be proved. A returned response becomes usable only after
the provider calls the context's exact one-use
`admit_protected_response(bounded_response_bytes)` method, the host guard admits
those exact bounded raw bytes and returns only an opaque operation-affine raw-
response handle. After the provider returns its ordinary closed capability
response, Core scans its canonical normalized bytes while the credential-use
fence remains held and joins that digest with the raw handle into the final
host-only response-admission digest. Every downstream release path verifies
that digest; it is operation state, never an ADR-117 field, and provider code
cannot release bytes directly.

`connection.authorization.oauth.network_binding.v1` seals the resource,
deterministic protected-resource metadata URI and exact source-document digest,
complete authorization-server-candidate-set digest, exact issuer and issuer-
selection-proof digest, authorization-server metadata URI/document digest,
authorization and token endpoints, exact loopback callback, endpoint roles and HTTPS coordinates,
the exact single-resource-indicator and RFC 9207 issuer-response commitments,
adapter/registration-selection+record and resource-endpoint-binding digests,
data-egress class, TLS/redirect policy, and `oauth_public_strict.v1` revision.
For every host-originated metadata or token
request, independently reject user-info, fragments, IP literals, non-HTTPS and
all forbidden address classes; resolve/recheck/bind public A/AAAA answers with
TLS hostname verification; use no proxy/DNS fallback; follow no redirect; and
revalidate syntax, currentness, deadline, and response-size bounds. Discovery
may use only deterministic well-known candidates derived from the configured
resource or prevalidated issuer; metadata cannot choose another origin.

These are three non-substitutable network policies:
`oauth_public_strict.v1` governs only host OAuth metadata/token control-plane
requests; `oauth_protected_resource_strict.v1` governs typed-provider bearer
data-plane requests; and `remote_mcp_strict` governs MCP data-plane requests,
including OAuth-bearer MCP. Passing, selecting, or caching one policy never
satisfies or relaxes either other policy.

Before redirect, the trusted presenter shows the exact connection/resource,
uniquely validated issuer/registration, both metadata documents, complete
candidate-set and issuer-selection evidence, requested default scopes, external
browser navigation, code-exchange effect, and proposed refresh-maintenance
authority bounded by the valid effective subset ultimately granted. Only the
exact current `connection.authorization.oauth.ceremony_approval.v1` allows Core
to derive browser/exchange scopes and, after proven exchange, the maintenance
grant. The pending bundle and operation commit before URL release;
the URL is one-shot launch material and is never logged, persisted, placed in
Branespace browser history, or returned by later status reads.

V1 requires the exact RFC 8707 resource-indicator mechanism. The authorization
request, authorization-code token request, and every refresh-token request each
carry exactly one canonical `resource` value equal to the sealed protected
resource—never zero, multiple, caller-selected, adapter-invented, or inherited
values. That value and its commitment are bound through the authorization
profile and generation, the downstream ceremony approval, every later
metadata/browser/code-exchange/maintenance scope and seal,
network/effect request commitments, credential-candidate validation fact,
authorization/profile/tool bindings, and access-token-release seal. A provider
that cannot honor this exact mechanism is explicitly unsupported/non-ready in
v1; a successful token response cannot waive the missing request binding.

The pending attempt and callback admission commit the protected-resource
document, complete authorization-server candidate set, authorization-server
document, issuer-selection proof, and ceremony-approval digests and revalidate
them before consuming state. The callback requires exactly one RFC 9207 `iss` value on both success and
error responses, and discovery readiness requires metadata to advertise
`authorization_response_iss_parameter_supported=true`. Core uses bounded state
only to locate, without consuming, the exact pending attempt; it then decodes
exactly one `iss` and requires RFC 3986 simple-string equality with that
attempt's unique sealed canonical issuer. Missing, duplicate, malformed,
unsupported, or mismatched issuer evidence rejects before CAS-consuming state,
code, or provider error material. V1 does not fall back to an
issuer-distinct redirect-URI strategy, infer issuer from browser origin, or
accept a provider-specific mix-up defense.

At code-exchange settlement, Core defines the effective scope set as the
canonical returned set or, when the standard response validly omits `scope`,
the exact presenter-approved requested set. It must be a subset of that
presenter-approved set. Any valid subset becomes the exact granted set, and
Core derives binding and refresh-maintenance authority only for that set. At
refresh settlement, the effective set is the canonical returned set or, on a
valid standard omission, the prior exact granted set. It must be a subset of
the prior set, and only exact equality may publish a credential revision under
the same authorization generation. That same-generation path also requires
exact equality of connection, authorization profile, registration selection
and selected record, adapter, protected-resource metadata, complete
authorization-server candidate set, authorization-server metadata, issuer-
selection proof, network binding, resource-indicator and resource-endpoint
bindings, resource, issuer, and principal; any change is ineligible for routine
refresh rather than silently creating a replacement binding.

After a complete response passes those rules and the complete candidate bundle
is written, append the metadata-only
`connection.authorization.oauth.credential_candidate.validation.v1` fact
before any binding publication/current-pointer CAS. It commits the exact
attempt/candidate digest, revisions/effective scopes, all connection,
registration-selection/record, profile, adapter, protected-resource metadata,
complete authorization-server candidate set, authorization-server metadata,
issuer-selection proof, network, resource-endpoint, resource-indicator,
provider, and package coordinates, authority-scope and grant digests, lease/
fence/dispatch commitments, and final currentness observation. It contains no
token, credential reference, or provider body. No ineligible-scope, malformed,
ambiguous, drifted, or incompletely quarantined candidate receives this fact.

A known complete code-exchange or refresh response with an effective superset,
or a refresh response with a non-equal subset, is written only to the complete
private quarantine inventory. It settles as `action_required` with a closed
scope-change reason except that a replacement ceremony whose predecessor was
`outcome_unknown` preserves `outcome_unknown` and both predecessor and new
candidate quarantines. Cancellation, expiry, or any other failure of that
replacement likewise cannot erase the predecessor uncertainty. It publishes no current bundle or binding and mints no
maintenance authority; v1 never turns a refresh-time reduction into a new
generation. Missing scope evidence where the standard requires it, malformed
or ambiguous evidence, or inability to durably quarantine the complete
candidate after dispatch becomes authorization `outcome_unknown`. Core never
guesses from requested scopes in those branches. Code exchange is never
retried; refresh uncertainty is likewise never replayed.

The local reconciliation branch that completes a missing publication requires
the complete candidate **and** its exact preexisting validation fact, exact
field equality, the expected prior revision, every original scope/grant/
registration/adapter/protected-resource-metadata/candidate-set/authorization-
server-metadata/issuer-selection/network/resource-endpoint/provider/package/currentness/
lease/fence precondition, and no competing commit. Reconciliation cannot mint
or repair that fact. A known-ineligible or stale candidate therefore remains
quarantined as `action_required` or `outcome_unknown` instead of becoming
eligible through recovery.

An operation begun from `outcome_unknown` may leave it only through an admitted
committed replacement generation that retains every unresolved predecessor in
custody, the closed local reconciliation protocol, or proven disconnect. A
failed or cancelled replacement is never evidence that the earlier mutation
did not occur.

Exercise the shared writer lease, all four reconciliation branches, concurrent
rotating refresh, connection update/disable/delete, authorization/scope/
principal/adapter drift, vault write then CAS loss, uncertain vault deletion,
late callback, Core crash at every boundary, replay, and issuer/resource mix-up
before admitting a dependent tool dispatch. Competing writer commands return
the existing bounded operation. `disconnected` requires proven removal of every
non-deleted custody-inventory entry across all generations—including pending,
reserved/written, current, superseded-unretired, quarantined, and deletion-
pending bundles; only a host-parsed standardized provider result can prove
`revoked`.

A 401/403, OAuth string/header, plugin claim, or adapter result is diagnosis,
not no-effect or replay authority. V1 performs no reactive refresh, scope step-
up, or automatic replay after protected-resource dispatch. When a trusted typed
leaf contract independently proves `no_effect`, that exact tool becomes
`action_required`; the user may complete a new explicit reauthorization,
rebind/regrant the profile, and start a new Run. Without that proof, ADR-159's
tool-effect `outcome_unknown` rule applies. Arbitrary MCP never derives no-
effect or replay authority from a remote response. Uncertain token exchange or
rotation before tool dispatch instead creates authorization `outcome_unknown`,
disables the exact tool, and does not terminalize unrelated work. No path
resumes or retries the prior Run. The only v1 OAuth transport retry is internal
to a fixed metadata-read or refresh-token effect before its host dispatch marker
with proof that no request byte left; code exchange is never retried, and a
protected-resource request is never replayed here.

For an admitted OAuth-backed protected-resource operation, an owning typed
provider receives only
`connection.authorization.oauth.protected_resource_context.v1`, sealed to the
exact provider/package, connection id and connection-binding digest,
authorization generation and authorization-binding digest, resource-indicator
and resource-endpoint-binding digests, resource, issuer, credential revision,
compatibility/network policy, bearer-response-
guard and recipient-acceptance digests, operation, and deadline. It must consume
the one-use dispatch marker and acquire the exact credential-revision use fence
before its no-argument `require_access_token()` consumes the one-use
`connection.authorization.oauth.access_token_release.operation_seal.v1` and
releases only the current access token for that call. The separately selected
MCP gateway instead uses ADR-159's
`agent.tool.remote_connection_context.v1` access-token membrane with the same
marker-before-token and refresh-CAS exclusion ordering. Neither path
reveals refresh credentials, code/verifier, client secret/reference, a vault,
selector, or refresh operation. Both resolve only the exact connection instance
already sealed into the provider or remote-source/profile binding; neither uses
ADR-074's default-by-type selector. The typed context is the only same-owner
exact-instance exception and the MCP context is the only cross-plugin
connection-use exception. Settlement or uncertainty invalidates the accessor,
context, and one-use release seal, but cannot revoke a bearer value already
copied by trusted plugin code; that value remains technically usable until
provider expiry or provider-side revocation. Branespace and plugin-authored
paths never directly serialize, persist, log, trace, emit, or return credential
values/references. A resource may nevertheless reflect or transform a bearer;
every raw and normalized response therefore remains behind
`connection.bearer_response_guard.v1` and the explicitly accepted recipient
non-reflection TCB described above. Exact/wrapper scanning is defense in depth,
not a claim that arbitrary model-bound content cannot contain a transformed
credential.

### Phase 7 — HTTP Surface

Keep all routes thin, strict, no-store, and framework-neutral behind endpoint
protocols. Require the local Shell bearer before parsing any ordinary command
body. The OAuth callback is the one deliberate exception and authenticates by
its exact one-use state.

#### Tool selection and catalog

Remote MCP connection creation and replacement reuse the existing exact
`POST /api/v1/connections` and `PUT /api/v1/connections/{connection_id}`
commands. An integration source uses its activated declaration; a custom source
uses the separate host-owned source commands below and typed relation to that
connection. Either path fixes and validates the allowed non-secret endpoint and
authentication fields; generic connection JSON cannot introduce headers,
OAuth metadata, client registrations, or alternate redirects.

Add these bounded read/command routes:

```text
GET    /api/v1/agent-tool-remote-sources
POST   /api/v1/agent-tool-remote-sources
GET    /api/v1/agent-tool-remote-sources/{source_id}
PUT    /api/v1/agent-tool-remote-sources/{source_id}
POST   /api/v1/agent-tool-remote-sources/{source_id}/disable
DELETE /api/v1/agent-tool-remote-sources/{source_id}

GET    /api/v1/agent-tool-remote-sources/{source_id}/remote-client-options
GET    /api/v1/agent-tool-remote-sources/{source_id}/remote-client-binding
PUT    /api/v1/agent-tool-remote-sources/{source_id}/remote-client-binding
DELETE /api/v1/agent-tool-remote-sources/{source_id}/remote-client-binding

GET    /api/v1/agent-tool-remote-sources/{source_id}/catalog-authority
GET    /api/v1/agent-tool-remote-sources/{source_id}/catalog-authority/{authority_requirement_id}
PUT    /api/v1/agent-tool-remote-sources/{source_id}/catalog-authority
DELETE /api/v1/agent-tool-remote-sources/{source_id}/catalog-authority
POST   /api/v1/agent-tool-remote-sources/{source_id}/catalog-operations
GET    /api/v1/agent-tool-remote-sources/{source_id}/catalog-operations
GET    /api/v1/agent-tool-remote-sources/{source_id}/catalog-operations/{operation_id}
GET  /api/v1/agent-run-sequential-function-tool-options
GET  /api/v1/agent-run-sequential-function-tool-composition-options

GET    /api/v1/agent-run-sequential-function-tool-composition-presets
POST   /api/v1/agent-run-sequential-function-tool-composition-presets
GET    /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}
GET    /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/tool-leaf-dependents
PUT    /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}
DELETE /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}

GET  /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements
POST /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements/authorize-all
POST /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements/{requirement_id}/revoke

POST /api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session
DELETE /api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session/{presenter_session_id}
GET  /api/v1/agent-runs/{job_id}/function-tool-operation-approval
     ?after_revision=N&wait_ms=N&presenter_session_id=OPAQUE_ID
POST /api/v1/agent-runs/{job_id}/function-tool-operation-approval/{approval_id}/approve
POST /api/v1/agent-runs/{job_id}/function-tool-operation-approval/{approval_id}/deny
```

Custom-source create/update accepts only bounded public source fields, one
existing connection id, expected source/relation revisions where applicable,
and an idempotency key. Core appends the exact brane events and relation; it
derives every digest and rejects endpoint/credential duplication. Disable and
delete are explicit, with deletion terminal and dependent bindings becoming
visibly stale. These routes never fabricate a plugin facet.

The remote-client options response returns only Core-issued opaque binding ids,
safe client labels and provenance, compatibility/readiness, and one immutable
`remote_client_options_snapshot_id`. The bounded response includes the current
saved-choice revision (zero before its first save). `PUT` accepts exactly one
opaque option id, that snapshot id, the connection id, expected choice revision,
and idempotency key; `DELETE` accepts the connection id, expected choice revision,
and idempotency key. GET inspection retains selected/cleared intent without
claiming runtime readiness. Core validates and persists the exact selected
client and the current `agent.tool.remote_source.binding.v1` snapshot; it
never chooses an option automatically,
even when only one is compatible. Catalog discovery remains unavailable
until this explicit binding exists and is current.

The catalog grant-requirement GET returns one Core-derived opaque source-level
requirement and revision for `mcp.catalog.read.authority_scope.v1`. Authorize or
revoke accepts only that opaque id, the expected source and grant revisions,
and an idempotency key. Neither command performs network work or grants
`mcp.tool.invoke`. Core derives the exact
`ai.branespace.core.remote_tool_catalog_caller` grant coordinate and reports
its safe active/currentness state; no client supplies or substitutes a caller.
For `static_bearer` or `oauth_bearer`, that trusted requirement presentation
also names the exact protected-resource recipient, the catalog/Shell and
possible selected-model disclosure lanes, the recipient non-reflection TCB,
and the bounded guard's inability to detect arbitrary transformations; the
grant is unavailable until presenter and policy accept those exact
commitments.
After `credential_reflection_blocked`, every relevant GET returns only the
closed `bearer_recipient_repair_required` readiness reason and the new Core-
derived requirement revision; the rejected payload is never returned. For a
static-bearer source, a later explicit catalog/profile authorization may create
a fresh acceptance revision only after the source, recipient, credential
binding, guard policy, presenter rendering, and host policy revalidate. For
OAuth, v1 deliberately has no standalone same-generation repair route: the
Shell or CLI reuses the complete metadata-discovery approval/discover and
ceremony-approval/start route sequence, producing a fresh credential and OAuth
authorization generation before fresh recipient acceptance. In both cases old
scopes stay stale until explicit profile rebind/regrant; no read, refresh,
idempotency replay, unchanged acceptance, or catalog retry clears the fence.
The separate catalog `refresh` command is the only explicit
discovery action and requires that exact catalog grant to remain current.

The option response returns catalog-issued binding ids, public display data,
Core-authored readiness/effect/egress labels, source and connection public
identity, and one aggregate `tool_options_snapshot_id` over the exact independent
source revisions, typed steward contract-policy/provider-policy digests and
activation evidence, and selected remote-client/registration-selection binding
revisions plus the current OAuth endpoint/resource-endpoint binding when
applicable. A remote tool's opaque binding id commits that exact client binding
so a profile save cannot substitute another gateway. Its bearer-authenticated
option and every derived catalog/profile grant requirement
also carry only the safe exact recipient label, guard policy revision, and
recipient-confidentiality/disclosure commitment needed for trusted rendering;
the client cannot edit or omit those fields.
It returns no provider secret, raw MCP schema
extensions, or invocation route. Refresh is an authorized bounded network
operation with an idempotency key and uses only the current explicit source/
client binding; GET reads only its durable/cache projection.

The first options page issues the snapshot id. Every later page supplies that
same id with its cursor, and Core either returns another page from the identical
bounded snapshot or rejects it as expired; clients never concatenate pages from
different source revisions. `agent-tools list` prints the id needed by the
profile create/replace command.

The new preset route family uses exact function-tool request/response schemas.
Its ordered tool list contains only binding ids plus the expected aggregate
`tool_options_snapshot_id`; Core rejects an expired snapshot or any changed
selected binding. It does not extend the existing strict v1-v4 sequential
preset union. The legacy routes never emit the new family, and their bytes and
discriminators remain unchanged. A new Shell merges the two bounded lists; an
old Shell sees only the legacy list and never receives an unknown discriminator.

The current GET review implementation additionally receives explicit computer
allowance and delegation lifetime, expected Profile revision, and the existing
presenter-session header. It fixes one per-operation computer predicate, returns
the exact prepared resource/policy summary, and owns that preparation until the
review expires. Subsequent Run preparation must match the full reviewed binding;
different limits require a fresh context-egress grant. This is an exposure of
the complete v2 binding rule, not a profile-only substitute for it.

Preset grant requirements are Core-derived opaque entries. The set contains
exactly one profile-level `model.infer.tools.authority_scope.v1` or
`model.infer.contextual_tools.authority_scope.v1` requirement for definition
and bounded result egress, its conjunctive
`agent.run.conversation_context_egress_authority_scope.v3` requirement for
conversation/selected-artifact disclosure, plus each selected tool's distinct
`agent.run.tool_use.authority_scope.v1` and typed-capability or
`mcp.tool.invoke.authority_scope.v1` leaf-effect requirements. GET returns that
complete current set, Core-derived dependency/blast-radius presentation, and
one immutable `grant_requirements_snapshot_id`. `authorize-all`
accepts only that snapshot, the expected preset revision, and an idempotency
key, then atomically persists every missing scope or none. Per-requirement revoke accepts
one opaque requirement id plus expected preset and grant revisions. The client
supplies no caller, capability, risk, raw scope, destination, or digest. There
is no grant-time network work. Missing per-selection Agent-use/leaf authority
disables that tool; missing profile-level model authority blocks all tool-
definition/result disclosure for that profile. Missing v3 authority prevents
context materialization rather than dropping history or falling back to the old
profile. Shared leaf/model/context revocation may affect other exact dependents
shown by Core and is not falsely labeled local to one row.

Reuse the existing
`POST /api/v1/agent-runs/sequential/challenges` and
`POST /api/v1/agent-runs/sequential/challenges/{challenge_id}/approval-decisions`
ceremony with an additive, exact function-tool-profile challenge variant. When
an eligible typed read-only selection uses `run_delegated`, the challenge shows
the complete bounded set of fully materialized canonical requests and digests,
destination, effect and egress classes, maximum call count, and expiry. The
approval decision seals only `agent.run.tool_delegation_allowance.v1`; denial,
expiry, stale challenge, or no trusted presenter creates no Run and no effect.
The later `POST /api/v1/agent-runs/sequential` start consumes that exact
allowance. No route accepts a wildcard, predicate, deferred model argument, or
approval Boolean, and old challenge variants remain byte- and behavior-exact.

Operation approval is a separate live-run presenter protocol, never a durable
grant or generic invoke route. After Shell bearer and exact-Origin admission,
the presenter-session POST returns only the exact public descriptor of the
host-created Job/tab-affine session under `no-store`. Core and the trusted Shell
derive its private MAC key from the existing private parent key using the exact
ADR-159 companion algorithm. Repeating metadata delivery grants no signing,
rotation, or reattachment authority. Keys remain memory-only and never enter
durable storage, logs, activity, Web Storage, or a plugin/model boundary; the
content-free session id remains part of the canonical approval binding.
DELETE explicitly invalidates the matching
session after an acknowledged dismissal/tab shutdown; unacknowledged transport
loss alone is not revocation. Expiry, rotation, authority loss, Origin change,
or Run termination invalidates the session and every unused nonce. The GET is a host-owned bounded long-poll over a
Core-issued monotone `approval_revision`; `after_revision` resumes without
busy polling and `wait_ms` is clamped to a host-fixed maximum. It wakes when a
pending challenge is published or changes, that challenge settles or expires,
presenter eligibility is lost, or the Run becomes terminal, and otherwise
returns the current bounded snapshot when the wait expires. The framework-
neutral application protocol is
`wait_for_function_tool_operation_approval(job_id, presenter_session_id,
after_revision, wait_ms)`;
disconnecting a waiter does not settle or authorize anything. Command authority
is checked before query parsing. The response returns at most one bounded pending
challenge containing trusted tool/source/destination labels, host-authored
effect and egress warnings, a bounded Core rendering of every exact validated
model-authored argument, the matching canonical-request commitment, expiry, and
an immutable approval snapshot—not a raw provider body, remote instructions,
token, or authority scope. A digest without that argument rendering is invalid.
For `local.http`, approve/deny accept only the opaque challenge/snapshot,
expected Run/worker generation, transport idempotency key, and the exact one-use
`agent.run.web_shell_tool_operation_presenter_proof.v1`; bearer and idempotency
provide no consent. The verified controlling-terminal `local.cli` branch has a
null Web-proof digest. Core CASes the content-free
`agent.run.tool_operation_approval.v1` record to approved or denied; approval is
separately and atomically CASed `approved -> consumed` with call-budget
reservation, Move creation, pre-effect intent, and the invocation seal. CAS
loss or uncertain readback dispatches nothing. An explicit presenter dismissal uses the
same deny command and is settled only after its acknowledgement; a dropped HTTP
waiter, browser tab, CLI process, or transport cannot itself prove presenter
loss. The same presenter session may resume by revision. Reattachment under a
different presenter-session id is an independently proven session change that
invalidates the pending record/lane with no effect; absent that, the challenge stays
pending until explicit denial, independently proven ineligibility, or expiry.
Arbitrary MCP always uses this path.
Denial, expiry, independently proven presenter loss, or no interactive presenter creates no Move or
effect, disables that tool for the Run, and returns the safe
`user_action_required` observation while unrelated work continues.
This presenter wakeup is not an `agent.activity.v1` event and introduces no
unknown v1 activity kind; activity remains presentation-only and the approval
revision protocol is the sole reliable discovery mechanism.

The compatibility probe is exact: a new Shell first requests
`GET /api/v1/agent-run-sequential-function-tool-options?limit=1`. `200` means
the feature exists, including an honestly empty option set; `404` means the Core
predates the feature; `401` is command-authority failure; and `503` means the
new feature exists but is currently unavailable. The Shell never renders a 404
or 503 as an empty catalog.

#### Durable receipts and Run inspection

Add:

```text
GET /api/v1/agent-sessions/{session_id}/turns/{turn_id}/tool-receipts
    ?after_sequence=0&page_limit=256
```

Return a bounded `conversation.turn.tool_receipt_page.v1` containing turn
correlation, summary state, counts, and items with only:

```text
attempt and nullable Move identity
sequence, trusted display name, safe source/connection identity
settlement, effect certainty, stage, safe reason, recovery
observed timestamp and nullable known-settlement/rejection timestamp
```

Use `200` for an empty page, `404` for mismatched session/turn, `422` for
malformed input, and `503` for unavailable or structurally inconsistent truth.
Do not embed an unbounded receipt list in every session response. This endpoint
returns only known settlement/rejection receipts; an unresolved attempt creates
no item, settlement, limitation count, or synthetic timestamp here.

Keep `agent.run.sequential.inspection.v1`, Move page v1, and the existing
`GET /api/v1/agent-runs/{job_id}` behavior unchanged. Add function-tool
inspection only at:

```text
GET /api/v1/agent-runs/{job_id}/function-tool-inspection
```

It returns exact `agent.run.sequential.function_tool_inspection.v1`, generic
tool Move metadata, bounded receipt linkage, the limitations flag, and an
`outcome_unknown` classification derived from a terminal uncertain turn plus
its dispatch-fenced, deliberately unclosed Move, Run, and Job. It never converts
those unclosed records into failed or completed facts. An old client never
receives this new schema from the legacy path.

#### OAuth

Add a separate `features/connection_authorizations/` surface and app-server
composition:

```text
GET    /api/v1/connections/{connection_id}/authorization-consumers
GET    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/client-registration-options
GET    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/client-registration-binding
PUT    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/client-registration-binding
DELETE /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/client-registration-binding
GET    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/public-metadata-adapter-options
PUT    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/public-metadata-adapter-binding
DELETE /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/public-metadata-adapter-binding
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/presenter-session
DELETE /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/presenter-session/{presenter_session_id}
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/metadata-discovery-approvals/prepare
GET    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/metadata-discovery-approvals/{approval_id}
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/metadata-discovery-approvals/{approval_id}/approve
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/metadata-discovery-approvals/{approval_id}/deny
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/ceremony-approvals/prepare
GET    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/ceremony-approvals/{approval_id}
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/ceremony-approvals/{approval_id}/approve
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/ceremony-approvals/{approval_id}/deny
GET    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/authorization
GET    /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/authorization/operations/{operation_id}?after_revision=N&wait_ms=N
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/authorization/discover
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/authorization/start
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/authorization/operations/{operation_id}/cancel
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/authorization/operations/{operation_id}/restart
GET    /api/v1/oauth/callback
POST   /api/v1/connections/{connection_id}/authorization-consumers/{consumer_binding_id}/authorization/disconnect
```

The bounded consumer-list route is the sole discovery path for the opaque
`consumer_binding_id`. Its immutable snapshot projects only exact complete
normalized remote-source bindings and exact typed provider/artifact/package/
contract-policy/profile/protected-resource-compatibility bindings for that
connection, plus consumer class, safe label, parent revisions, and closed
readiness. It issues no registration, adapter, authorization, or grant and
selects nothing. Pagination remains within one Core snapshot; source/provider/
facet drift invalidates the consumer before any child route accepts it.

Every setup, readiness, ceremony, operation, and disconnect route is addressed
by both the exact connection and opaque `consumer_binding_id`. Core rejects a
consumer from another connection, an operation from another consumer, or a
consumer whose sealed parent revisions drifted. This discriminator selects the
one client-registration selection, typed compatibility facet when applicable,
adapter seal, authorization identity, and resource join; a connection id alone
never chooses among multiple independently current remote or typed consumers.

Registration options are a bounded Core-issued compatible snapshot over the
already complete remote-source binding or exact typed-capability consumer
binding and independently current validated records. They expose only opaque
consumer/option ids and safe provenance/readiness. `PUT` accepts exactly one
path-bound opaque consumer binding id, one option id, its immutable snapshot, and the expected
consumer/connection/catalog revisions; `DELETE` accepts the expected selection
revision. Neither defaults the sole option or mutates a registration. Core
persists the correct closed `remote_mcp` or `typed_capability` variant of the downstream
`connection.authorization.oauth.client_registration_selection.v1`; no
provider/source parent or registration digest incorporates that selection. The consumer-addressed inspection GET reports
the selected record and safe currentness only. Registration creation,
replacement, and retirement remain unavailable through ordinary HTTP.

For `typed_capability`, the opaque consumer binding commits the exact provider,
provider-plugin, activated artifact, contract package, typed contract policy,
authorization profile, and
`connection.authorization.oauth.protected_resource_compatibility.v1` facet
digests; `remote_mcp` commits the normalized remote-source binding and omits
those typed fields. Impossible mixtures reject.

Adapter options return bounded Core-issued opaque ids, public labels,
compatibility/readiness, provenance, and one immutable snapshot, but only after
the exact consumer's registration selection and selected record are current.
The option snapshot is constrained to and commits that selection and record.
PUT accepts only one binding id, that snapshot, and expected connection/
registration-selection/record revisions; DELETE accepts the same expected
parents and current adapter revision. Both are idempotent trusted setup
commands, choose no default even for one option, and persist the exact
currentness seal. Clearing or drift makes authorization/profile readiness
explicitly stale. Consumer-addressed registration-binding GET is inspection-
only and returns only safe public compatibility, origin class, immutable
coordinate/digest, and closed `client_registration_required` reasons; no
ordinary HTTP registration mutation route exists.

Authorization and option responses expose separate safe readiness for source,
registration selection, endpoint projection, resource/endpoint match, and
authorization binding, plus the independently current bearer-response-guard
policy and recipient-confidentiality-acceptance revision for each response-
release path. Closed reasons distinguish missing/stale selection, projection
drift, origin mismatch, path-not-equal-or-descendant, and recipient acceptance
missing, stale, or reflection-fenced without returning a bearer, secret,
arbitrary endpoint diagnostics, registration payload, or rejected response.
No ready response is emitted unless the remote/typed endpoint projection and
OAuth endpoint projection agree exactly, the downstream resource-endpoint
binding is current, and the independent guard/acceptance join is current. That
overlay never mutates the OAuth lifecycle or binding generation, and a
credential refresh cannot repair an invalid acceptance.

The Web Shell first creates a consumer-bound presenter session. Core returns
the session id and MAC key once under `Cache-Control: no-store`; the Shell keeps
both only in memory, never Web Storage, URL/history, logs, or plugin custody.
Expiry or explicit DELETE makes later proofs invalid. A dropped HTTP wait or
closed tab alone neither proves presenter loss nor decides an approval.

`metadata-discovery-approvals/prepare` is the first explicit Connect/reauthorize
command. It obtains the credential-mutation lease and creates exactly one
durable content-free `connection.authorization.oauth.metadata_discovery_approval.v1`
record in `prepared`, returning only its id, challenge, trusted-rendering
commitment, option snapshot, safe terms, revision, and deadline. The terms cover
the exact connection/resource, selected profile/registration and single issuer
constraint, deterministic protected-resource and authorization-server
well-known candidates, selected adapter, `oauth_public_strict.v1`, bounded read
count, and `high/read_only` metadata effect—never browser, code exchange, or
maintenance. Web approve/deny carries one
`connection.authorization.oauth.web_shell_presenter_proof.v1` under that
memory-only key, binding phase `metadata_discovery`, record/challenge, exact
decision, rendering/options, actor/fingerprint/local authority/Origin,
issued-at/expiry, and one-use nonce. A verified proof only CASes `prepared` to
`approved` or `denied`; bearer and idempotency are transport controls, not
consent. `authorization/discover` accepts only the approved record id/digest,
expected revision, and idempotency key. The coordinator atomically CASes it to
`consumed` with the finite discovery reservation, then performs only the
separately sealed bounded metadata GETs. CAS loss dispatches nothing.

The operation GET is a bounded revision/long-poll wakeup for approval state,
each protected-resource candidate result, the complete canonical
authorization-server candidate set, authorization-server observation, issuer-
selection proof, readiness/failure/expiry, and operation settlement. It returns
only closed safe reasons for missing, malformed, canonical-duplicate, zero,
multiple-success, conflicting, or stale evidence. Disconnecting a waiter does
not settle or cancel the operation.

Only after the exact issuer-selection proof is complete and current may
`ceremony-approvals/prepare` create the second independent content-free
`connection.authorization.oauth.ceremony_approval.v1` record in `prepared`.
Its safe rendering covers both metadata documents, complete candidate set,
uniquely selected issuer, requested default scopes,
`high/external_navigation` browser launch,
`critical/credential_mutation` code exchange, proposed same-scope
`critical/credential_mutation` refresh maintenance, and the exact bearer
recipient/non-reflection assumption plus universal response-guard limitation.
Its Web decision uses a fresh
`connection.authorization.oauth.web_shell_presenter_proof.v1` with phase
`browser_ceremony`; a discovery-phase proof cannot satisfy it. The decision
again only transitions the record. `authorization/start` accepts the approved
ceremony id/digest and expected evidence/operation/lease revision, then
atomically CASes it to `consumed` with browser-launch reservation and bounded
browser/exchange scopes. Only after that CAS may it return one validated short-
lived authorization URL; maintenance authority is created only after proven
exchange for the exact effective granted set. Neither endpoint accepts a raw
issuer, resource, scope, endpoint, callback, Boolean consent, token, or secret.

Status and operation inspection never return the URL after its one initiating
response, nor tokens, state, code, raw scopes, vault coordinates, provider
bodies, or secret references. They expose the closed distinction between a
known quarantined scope change requiring action and ambiguous or quarantine-
uncertain `outcome_unknown`. A competing writer returns the current bounded
operation rather than starting another. The two approval records, Web proofs,
and their consumption revisions are non-interchangeable; no route combines
metadata consent with browser/exchange consent or releases browser material
before deterministic issuer selection.

An explicit reauthorization may transition `ready -> authorizing` only while
holding the shared credential-mutation lease. That transition fences every new
protected-resource use and durably retains the formerly ready binding and
credential as the exact predecessor, but the predecessor is not usable while
the replacement owns the fence. A discovery-stage or otherwise proven pre-
exchange no-effect cancellation/failure may return to `ready` only after Core
revalidates that exact predecessor binding, credential revision, all metadata/
candidate/issuer parents, grants, and currentness. If that proof or revalidation
fails, or code exchange may have occurred, Core preserves the applicable
`action_required` or `outcome_unknown` state instead of guessing.

Cancel and restart are explicit recovery commands for a pending discovery or
browser ceremony, not credential-operation replay. Each requires bearer authority, an
idempotency key, the opaque operation id, and the expected operation/lease
revision. Core admits either command only while the code-exchange dispatch
marker is unconsumed and it can prove that no token-request byte left the host.
Cancel CAS-invalidates the pending state, PKCE material, launch URL, and
callback admission; queues the private pending bundle for evidence-backed
cleanup; advances or releases the shared mutation lease; and returns the prior
proven authorization state or, only when the predecessor was not
`outcome_unknown` and the known failure independently requires another
ceremony, `action_required`. An attempt begun from `outcome_unknown` retains
that exact predecessor and every unresolved quarantine, so cancellation,
expiry, or proven pre-exchange failure returns to `outcome_unknown`. A later
callback necessarily loses that fence. Restart first performs that same proven pre-exchange
invalidation, then begins a wholly fresh two-stage command: a new metadata-
discovery approval record and presenter decision, fresh observations/candidate
set/issuer proof, and only then a new ceremony approval record and decision. It
rotates state, PKCE, nonce, URL, operation id, evidence generation, and lease
generation, and releases the new URL only for that initiating user gesture. It
never reuses a record, Web proof, metadata authority, code, URL, or exchange
attempt.

Once the code-exchange dispatch marker is consumed, both commands refuse with
a bounded conflict and the current operation/reconciliation status. Known
settlement is inspected normally; uncertain settlement becomes authorization
`outcome_unknown` and follows local-only reconciliation. No surface may call
the token endpoint again, restart the exchange, or translate this conflict
into a fresh ceremony until Core has reached an admitted terminal/reconciled
state. Cancellation of a public wait or browser window alone never proves
pre-dispatch and does not invoke either command.

For a Shell-originated Start, the admitted dedicated OAuth envelope carries the
`local.node.operator` initiator with `local.http` origin; it is not serialized
as a plugin caller and never enters ADR-034's generic path. Automatic refresh
uses only the manifest-declared first-party caller and exact five-field grant.
Public responses expose neither the invocation envelope nor private effect
transport, and trace reads contain only the sanitized durable projection.

The callback manually parses a bounded exact query, never logs or echoes it,
and returns a fixed minimal page with `Cache-Control: no-store`,
`Referrer-Policy: no-referrer`, and restrictive CSP. The Shell polls status.
Where the user agent permits it, the fixed completion page immediately replaces
the query-bearing callback history entry with a fixed local completion path;
the raw callback URL must not remain in Branespace-managed navigation history.
The callback revalidates the exact adapter seal and shared mutation lease before
every state transition. Host recovery performs the four-branch local-only
reconciliation behind the coordinator; public clients may inspect its durable
operation/status but cannot select a branch or cause a remote replay.

Disconnect requires bearer/idempotency and accepts no body/query. It first
fences new tool/refresh admission, waits for the current bounded owner to settle
or enter reconciliation, obtains the next lease generation, and removes all
non-deleted inventory coordinates across every generation: pending, reserved or
written candidates, current, superseded-unretired, quarantined, and deletion-
pending. Only exact deletion proof for that complete inventory publishes
`disconnected`; uncertain deletion preserves every unresolved inventory entry
and status. Connection deletion applies the same proof. It never claims
or attempts remote revocation. `revoked` appears only after a host-parsed
standardized provider result proves it. Successful Connect/Reconnect creates a
new authorization binding, so the user must rebind and regrant the profile for
a newly prepared turn; no route resumes a Run, retries a tool, or replays the
prior proposal.

Do not add `/tools/invoke`, `/mcp/call`, retry, raw OAuth exchange, or generic
provider endpoints. Update connection mutation inventories, surface hygiene,
and route-count architecture tests only after ADR-160 is Accepted.

Expected Core seams are the existing framework-neutral contracts under
`branespace/surfaces/http/features/agent_sessions` and
`agent_runs`, their adapters under `branespace/app/server/features`, the
sequential preset surface, and new matching `connection_authorizations` and
tool-option feature packages. `HttpServices` gains only the focused optional
endpoint protocols. Surface modules must not import app services, SQLite, the
vault, or a concrete plugin.

### Phase 8 — CLI

Add commands that call the same application services as HTTP:

```text
branespace agent-tools remote-sources list
branespace agent-tools remote-sources create --connection CONNECTION_ID \
  --display-name NAME --authentication none|static_bearer|oauth_bearer
branespace agent-tools remote-sources update SOURCE_ID \
  --expected-source-revision N [closed public fields]
branespace agent-tools remote-sources disable SOURCE_ID \
  --expected-source-revision N
branespace agent-tools remote-sources delete SOURCE_ID \
  --expected-source-revision N
branespace agent-tools remote-clients list --source SOURCE_ID
branespace agent-tools remote-clients select --source SOURCE_ID \
  --remote-client-binding BINDING_ID \
  --remote-client-options-snapshot-id SNAPSHOT_ID \
  --expected-source-revision N
branespace agent-tools remote-clients clear --source SOURCE_ID \
  --expected-source-revision N
branespace agent-tools catalog-grant-requirement show \
  --source SOURCE_ID
branespace agent-tools catalog-grant-requirement authorize \
  --source SOURCE_ID --requirement REQUIREMENT_ID \
  --expected-source-revision N --expected-grant-revision N
branespace agent-tools catalog-grant-requirement revoke \
  --source SOURCE_ID --requirement REQUIREMENT_ID \
  --expected-source-revision N --expected-grant-revision N
branespace agent-tools list [--source SOURCE_ID]
branespace agent-tools refresh --source SOURCE_ID
branespace agent-tools grant-requirements list --preset PRESET_ID
branespace agent-tools grant-requirements authorize-all \
  --preset PRESET_ID --requirements-snapshot-id SNAPSHOT_ID \
  --expected-preset-revision N
branespace agent-tools grant-requirements revoke \
  --preset PRESET_ID --requirement REQUIREMENT_ID \
  --expected-preset-revision N --expected-grant-revision N
branespace connections create --connection-type-id TYPE_ID \
  --display-name NAME --settings-json DOCUMENT --secret-refs-json DOCUMENT
branespace connections update CONNECTION_ID --display-name NAME \
  --settings-json DOCUMENT --secret-refs-json DOCUMENT
branespace agent-runs function-tool-presets list
branespace agent-runs function-tool-presets show PRESET_ID
branespace agent-runs function-tool-presets delete PRESET_ID
branespace agent-runs function-tool-inspect JOB_ID
branespace agent-runs function-tool-approval show JOB_ID
branespace agent-runs function-tool-approval approve JOB_ID APPROVAL_ID \
  --approval-snapshot-id SNAPSHOT_ID --expected-worker-generation N
branespace agent-runs function-tool-approval deny JOB_ID APPROVAL_ID \
  --approval-snapshot-id SNAPSHOT_ID --expected-worker-generation N
branespace agent-sessions tool-receipts SESSION_ID TURN_ID \
  [--after-sequence N] [--page-limit N]
branespace connections oauth-consumers list CONNECTION_ID
branespace connections oauth-adapters list CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID
branespace connections oauth-adapters select CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID \
  --adapter-binding BINDING_ID --adapter-options-snapshot-id SNAPSHOT_ID \
  --expected-connection-revision N --expected-registration-selection-revision N \
  --expected-registration-revision N
branespace connections oauth-adapters clear CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID \
  --expected-connection-revision N --expected-registration-selection-revision N \
  --expected-registration-revision N --expected-adapter-revision N
branespace connections oauth-client-registrations list [--source SOURCE_ID]
branespace connections oauth-client-registrations show REGISTRATION_ID
branespace connections oauth-client-registrations options CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID
branespace connections oauth-client-registrations select CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID \
  --registration-binding BINDING_ID \
  --registration-options-snapshot-id SNAPSHOT_ID \
  --expected-consumer-revision N --expected-connection-revision N \
  --expected-catalog-revision N
branespace connections oauth-client-registrations clear CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID --expected-selection-revision N
branespace connections oauth-client-registrations register \
  --source SOURCE_ID --authorization-profile PROFILE_ID \
  --issuer-constraint URI --resource-constraint URI --client-id CLIENT_ID \
  --client-class public|confidential \
  --client-auth none|client_secret_basic|client_secret_post \
  [--default-scope SCOPE]... [--allowed-scope SCOPE]... \
  [--client-secret-requirement NAME]
branespace connections authorization-status CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID
branespace connections authorization-operation CONNECTION_ID OPERATION_ID \
  --consumer-binding CONSUMER_BINDING_ID
branespace connections authorization-discover CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID [--timeout-seconds N]
branespace connections authorize CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID \
  [--no-open] [--timeout-seconds N]
branespace connections authorization-cancel CONNECTION_ID OPERATION_ID \
  --consumer-binding CONSUMER_BINDING_ID \
  --expected-operation-revision N --expected-lease-generation N
branespace connections authorization-restart CONNECTION_ID OPERATION_ID \
  --consumer-binding CONSUMER_BINDING_ID \
  --expected-operation-revision N --expected-lease-generation N \
  [--no-open] [--timeout-seconds N]
branespace connections disconnect CONNECTION_ID \
  --consumer-binding CONSUMER_BINDING_ID
```

The standalone `function-tool-presets` family exposes `list`, `show`, and
revision-checked `delete`, with closed, quoted JSON output for saved public
intent. ADR-163 requires current mounted-generation custody for creation and
complete replacement; those operations use the hosted profile surface and its
exact snapshot/ordered-binding-ID request. The standalone CLI cannot submit a
saved binding or computer selection as a substitute for that custody. The new
family has no legacy default command and does not widen the existing
`sequential-presets` grammar.
`remote-clients list` prints the immutable client-options snapshot and opaque
binding ids for the exact `--source`; the connection remains a committed parent
derived by Core and is never the source selector. `select` or `clear` is always explicit, including when list returns
one compatible client; selection persists the exact source/client binding and
starts no catalog request or tool call. A later profile save retains that
binding through its catalog-issued remote tool ids and aggregate tool-options
snapshot.
The catalog grant commands manage only the exact source-level catalog scope;
`refresh` is the separate explicit bounded `mcp.catalog.read` network action;
it invokes no remote tool and grants no `mcp.tool.invoke` authority.
`grant-requirements authorize-all` accepts the Core-issued immutable requirement
snapshot and persists every missing current preset bundle atomically;
`revoke` accepts one opaque requirement id and expected revisions. Core derives
every grant coordinate and reports the distinct model-tools, v3 conversation-
context, per-selection Agent-use, and leaf-effect scopes, including whether a
shared model/context/leaf revoke affects more than one selected tool/profile.
For every bearer-authenticated source, the CLI presents the exact recipient,
catalog/result disclosure destinations, non-reflection TCB, and guard
limitation from Core before catalog or profile authorization; the accepted
commitment is not inferred from a general connection grant.
On `credential_reflection_blocked`, CLI status/list commands print only the
closed repair-required reason to stderr and no remote payload. They never retry.
For static bearer, the operator must explicitly authorize the newly issued
catalog requirement and then rebind/regrant affected profiles; for OAuth, the
operator must run the complete fresh two-stage `authorization-discover` then
`authorize` flow and then rebind/regrant;
ordinary refresh is not repair. Each path creates a fresh acceptance revision
only after Core revalidates the recipient, source/provider, credential and
authorization binding, presenter, and policy. The static path changes no OAuth
state; the OAuth path deliberately publishes a fresh credential and
authorization generation.
Outside the dedicated controlling-terminal registration ceremony's bounded public issuer/resource/scope
constraints, never accept provider ids, raw authority scopes, risk, schemas,
tool arguments, OAuth code/token/scope/issuer, redirect URI, or arbitrary
authorization URL as command arguments.

Remote-source commands append only the exact host-owned brane events and typed
relation. Registration option/select/clear commands consume only Core-issued
opaque consumer ids, options, and snapshots and never create, replace, or
default a record. They persist or clear the downstream selection without
changing either parent digest. For a typed consumer, the opaque binding includes
the exact protected-resource-compatibility-facet digest as well as provider,
artifact, package, contract-policy, and profile parents. Only after that
selection is current does `oauth-adapters list` return options constrained to
its selected-record revision; adapter select/clear consumes that Core snapshot
and exact registration parents and never defaults the sole option. Registration mutation is available only from the
controlling-terminal command above; list/show are safe inspection everywhere.
The register command sends bounded public fields and a named vault requirement
to Core validation, never a secret value, callback, remote document, or dynamic
discovery result. A changed registration is a new immutable coordinate, not an
in-place mutation. Core fixes the sole v1 scope-derivation policy to `default`;
the CLI exposes no runtime step-up selector.

`oauth-consumers list` is the sole CLI discovery path for the opaque
`--consumer-binding`: it pages one immutable Core snapshot of exact remote and
typed consumers for that connection, including safe origin/currentness, and
selects nothing. Every later command rejects a consumer from another connection
or a stale parent rather than inferring one from a source label or tool name.

Every adapter, authorization-status, discovery, ceremony, operation, cancel/restart, and
disconnect command requires the same opaque `--consumer-binding` in addition to
the connection id. Core verifies that discriminator and all parent revisions;
the CLI never chooses a registration selection, adapter seal, or authorization
identity from the connection alone when several consumers share it.

`authorization-status` reports source, registration-selection, endpoint-
projection, resource/endpoint-match, and authorization readiness separately.
It prints only Core's closed safe reason, such as selection drift, origin
mismatch, or path mismatch; it never prints a bearer, secret, registration
payload, or provider body. A resource/endpoint mismatch blocks Connect,
catalog access, and invocation rather than offering a CLI override.

`authorization-discover` runs only stage one. Core creates the content-free
metadata-discovery approval record in `prepared`; the CLI renders the exact
connection/resource, registration and single-issuer constraint, deterministic
well-known candidates, selected adapter/public-network policy, bounded read
count, and metadata-only risk/effect. A verified explicit controlling-terminal
decision records `local.cli` and a null Web-proof digest and CASes the record to
`approved`; the coordinator separately CASes `approved -> consumed` with the
finite discovery reservation. There is no `--yes` or noninteractive consent.
The command waits on the monotone operation revision and reports only bounded
safe progress/reasons to stderr, including protected-resource observation,
complete canonical candidate set, authorization-server observation, and unique
issuer proof. Its final machine-readable status goes to stdout. It cannot open
a browser, exchange a code, or grant maintenance.

Only after that exact issuer proof is current does `authorize` create and
present the distinct content-free browser-ceremony approval in `prepared`:
both metadata documents, complete candidate set, selected issuer, requested
default scopes, browser and code-exchange effects, proposed same-scope refresh
maintenance, and bearer recipient/non-reflection/response-guard limitation.
The second explicit controlling-terminal decision again uses the `local.cli`
null-Web-proof branch and cannot reuse the discovery decision. Core consumes
the approved record atomically with browser-launch reservation; the CLI then
opens the system browser by default through the sealed browser-launch transport
with no opener or referrer relationship. Neither command accepts raw scope,
issuer, URL, callback, Boolean consent, provider id, or secret.
`--no-open` prints the short-lived URL once and waits/polls; diagnostics go to
stderr and never include callback query or provider body. The URL always targets
Core's one exact prevalidated `/api/v1/oauth/callback`; the CLI does not create
an alternate receiver or redirect identity. `authorization-operation` exposes
only bounded durable lease/stage/outcome inspection, including a safe closed
scope-change/action-required reason versus authorization `outcome_unknown`,
never returned raw scopes. `authorization-cancel` and
`authorization-restart` first inspect that exact operation and are available
only while Core reports a proven unconsumed code-exchange dispatch marker.
Restart begins a wholly fresh `authorization-discover` stage and approval,
rebuilds current metadata/candidate/issuer evidence, and only then presents a
fresh ceremony approval. It rotates both record/proof pairs, operation, lease
generation, evidence generation, state, PKCE, nonce, and URL and reuses none of
the prior attempt. After exchange dispatch either command prints the bounded refusal and
reconciliation status to stderr and never retries or starts a replacement
exchange. `disconnect` reports
waiting on the current writer when applicable and says it proved local custody
removal only after completion, never that the provider revoked access.
The admitted one-shot envelope uses the `local.node.operator` initiator with
`local.cli` origin and the dedicated OAuth effect/trace path; CLI code never
constructs the envelope, effect context, or transport itself.

Before starting a function-tool Run, the CLI handles the additive sequential
challenge variant for every eligible `run_delegated` typed tool. It prints the
complete bounded fully materialized request set and digests, destination,
effect/egress classes, maximum calls, and expiry to stderr, takes one explicit
controlling-terminal decision, and submits the existing challenge decision.
Approval yields only the exact allowance consumed by start. Denial, expiry,
staleness, or no TTY starts no Run; there is no wildcard, free-form predicate,
`--yes`, or reusable blanket approval.

During a foreground function-tool Run, the controlling terminal is the trusted
presenter for `per_operation` approval. It attaches an abortable bounded
long-poll to the exact Job using the last `approval_revision`, alongside but
independent of the safe activity stream, and resumes across ordinary wait
timeouts without busy polling. Print the host-authored tool,
destination, unclassified-effect/egress warning, bounded Core rendering of
every exact validated model-authored argument, matching canonical request
commitment, and expiry to stderr; read an explicit approve/deny choice from the
controlling terminal; and submit only the opaque challenge snapshot. A digest
alone is insufficient. The record already exists in `prepared`; a verified TTY
decision CASes it to `approved` with a null Web-proof digest, and later Move
admission alone CASes `approved -> consumed` atomically with budget, Move,
intent, and seal. Never print raw provider bodies or let remote
descriptions supply the warning. With no TTY before attachment, or with an
independently proven TTY/presenter-eligibility loss while attached, submit no
fabricated decision or Web proof: Core alone CASes the matching record to
`invalidated` and the CLI waits for that acknowledgement before reporting the
lane disabled. Only an actual explicit TTY Deny transitions `prepared ->
denied`. Process or transport disappearance alone does not settle the
challenge; the same presenter session may reconnect by revision. An explicitly
acknowledged presenter-session replacement can independently invalidate the
old lane with no effect; otherwise it remains pending until explicit denial,
independent invalidation, or expiry. Expiry, invalidation, or acknowledged denial fails that lane closed
without dispatch, continues unrelated work, and does not hang. The
explicit approval commands attach to the same pending challenge; they are not
blanket or reusable authorization. `function-tool-approval show` performs an
immediate `wait_ms=0` read through the same revision protocol. Terminal Run
state or CLI cancellation stops the waiter; a transport disconnect or
unacknowledged process loss does not settle the challenge. There is no new
`agent.activity.v1` approval-wakeup kind.

`tool-receipts` exits zero for a normally completed turn with known tool
limitations and returns no synthetic item for an unresolved attempt.
`function-tool-inspect` exits nonzero for Run failure or its derived tool-effect
`outcome_unknown` classification. Existing command output and snapshot
contracts remain unchanged; only `function-tool-inspect` emits the new exact
inspection schema.

Every foreground CLI execution of a function-tool profile consumes the same
safe activity stream as the Shell. Status, tool milestones, sanitized
`reasoning_summary` text, slow-operation elapsed time, limitations, and
Reconnect/new-turn guidance go to stderr. Only the final user-facing response
goes to stdout. A known tool limitation does not make the command nonzero;
host-integrity failure and **tool-effect** `outcome_unknown` do. Authorization
`outcome_unknown` before tool dispatch is a known limitation, not a nonzero
uncertain-turn exit. Neither stream includes raw
arguments, results, provider bodies, callback queries, credentials, or hidden
reasoning.

Expected CLI seams are
`../../branespace/app/cli/commands/agentic/agent_sessions.py`, a focused connection-
authorization command module rather than further growing
`commands/administration.py`, the sequential preset parsers/runtime under
`branespace/app/cli/sequential`, and their presenters. CLI code performs no
provider/OAuth logic and receives no vault or plugin runtime handle.

### Phase 9 — Web Shell

#### Profiles

In Settings → Profiles, add a `Tools (optional)` section to the existing
focused profile dialog. Group options by typed integration or custom MCP source.
Each row shows a checkbox, trusted public name/source, bounded untrusted remote
description when applicable, Core-authored readiness, and effect/egress
presentation such as `Read-only`, `Can make changes`, or `Unclassified external
tool`. Remote descriptions are visually identified as server-provided and never
rendered as trusted instructions.

The editor loads tools only from
`GET /api/v1/agent-run-sequential-function-tool-options`, creates the new family
through `POST /api/v1/agent-run-sequential-function-tool-composition-presets`,
and replaces it through
`PUT /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}`.
It loads grant bundles through
`GET /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements`,
atomically authorizes them through
`POST /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements/authorize-all`,
and revokes one through
`POST /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements/{requirement_id}/revoke`.
It never sends the new discriminator to an old strict preset route.

The Shell explicitly selects the text or contextual execution profile and
submits only selected binding ids, the aggregate
`tool_options_snapshot_id`, and the expected preset revision. Unready items are
disabled with an exact safe reason and `Manage in Connections`.
For a remote tool, that opaque binding id commits the exact independently
selected `agent.tool.remote_client.v1` binding; profile save rejects a missing,
ambiguous, stale, or substituted client rather than following the currently
available gateway.
Retain a stale saved selection visibly and block save until the user repairs or
removes it; never silently drop or substitute it. Keep load/save progress and
errors inside the owning dialog with `aria-busy`, including profile creation.
After successful creation, refresh the composition profile selector so a new
local Ollama or tool-enabled profile appears without restarting Core.

After selection, show the Core-derived persistent set as one profile-level text
or contextual model-tools requirement, its conjunctive v3 conversation-context
egress requirement, plus each tool's Agent-use and exact typed/MCP leaf-effect
requirements. The model scope covers definitions, successful projected
results, and the complete permitted result-source set; the v3 scope separately
governs conversation/selected-artifact context and cannot be replaced by v2.
One explicit `Authorize selected tools` action sends the immutable snapshot to
`authorize-all` and persists every missing scope atomically. Each requirement
has Revoke, but the confirmation uses Core's dependency display: a per-
selection Agent-use revoke disables that selection, while a shared leaf or
profile-model revoke may block multiple exact paths. Never claim that revoking
one requirement alters only the row beside it.
For a static- or OAuth-bearer selection, the trusted grant rendering also names
the exact credential recipient, which catalog/result material may reach the
Shell and selected model, the non-reflection TCB, and the exact/wrapper guard's
limitations. The Shell sends only Core's opaque acceptance commitment and does
not infer acceptance from connection setup or another profile.
If Core reports `credential_reflection_blocked`, show only a prominent
`Bearer recipient repair required` state; never render the rejected response or
offer Retry. Mark every dependent catalog, authorization/resource, provider,
Agent-tool, and direct-caller row non-ready. Static-bearer repair requires a
fresh explicit catalog-recipient acceptance followed by profile rebind/regrant;
OAuth repair requires a wholly fresh two-stage reauthorization followed by
rebind/regrant; there is no standalone recipient-repair endpoint. The guard hit
itself changes no OAuth lifecycle generation, while successful reauthorization
publishes a new one. A
readiness poll, refresh, or unchanged acceptance never clears the state.

When Run preparation publishes the additive `run_delegated` challenge, show a
trusted pre-Run review of the complete bounded, fully materialized canonical
request set and digests, destination, effect and egress classes, maximum call
count, and expiry. One explicit decision may create only
`agent.run.tool_delegation_allowance.v1`; closing/denying/expiry prevents Run
creation, and the UI offers no wildcard, predicate, or “always allow”.

Persistent authorization does not replace live operation approval. When a Run
is active, the focused tab first establishes the exact Job-affine presenter
session through the dedicated bootstrap route and retains its opaque id/MAC key
only in memory until expiry, rotation, explicit release, or Run termination; it
never uses Web Storage or sends the key back. The Shell then maintains one abortable bounded approval long-poll for the
exact Job, resumes it from the last `approval_revision`, and stops it on tab
closure or terminal Run state. A wait timeout simply reattaches; tab switching
does not create a second waiter or infer approval state from activity or the
spinner. When the protocol publishes a pending `per_operation` challenge, show a focused trusted-host
dialog tied to that tab and exact tool lane. Render only Core's sealed tool,
destination, host-authored unclassified-effect/egress warning, bounded rendering
of every exact validated model-authored argument, matching canonical request
commitment, and expiry; a digest alone is insufficient, and remote text cannot
supply labels or policy. Approve, Deny, or explicit dialog dismissal submits the
opaque challenge snapshot once; dismissal maps to the same deny command and is
complete only after Core acknowledges it. Approve or Deny carries the one-use
MAC-authenticated `agent.run.web_shell_tool_operation_presenter_proof.v1` under
the memory-only presenter-session key and CASes the already `prepared`
`agent.run.tool_operation_approval.v1` record to `approved` or `denied`; later
Move admission alone atomically CASes `approved -> consumed`. Closing a tab or losing its HTTP
waiter merely detaches and does not prove presenter loss or settle the
challenge; the same presenter session may resume from its revision. Reattachment
under a different presenter-session id revokes the lane with no effect.
Acknowledged denial, expiry, or independently proven presenter
ineligibility creates no Move/effect, disables that tool for the Run, and lets
unrelated work continue. Do not offer “always allow”, approve
all future calls, or a plugin-rendered approval surface. A non-visible tab shows
an accessible `Approval needed` badge instead of spinning without explanation.
The badge and dialog survive ordinary HTTP reconnect by rereading the revision
snapshot; no new `agent.activity.v1` kind is emitted or accepted for wakeup.

Historical preset families remain readable and editable only under their
existing rules. Do not reinterpret fixed image/Web-search fields as generic
tools. The new profile retains selected specialized roles beside its function
tools, with their existing distinct callbacks and settlement rules.

#### Connections and OAuth

Keep custom MCP under Settings → Connections. Add a host-owned remote-MCP
editor selected by a trusted presentation discriminator with display name,
remote HTTPS resource URL, supported authentication mode, declared secret
fields, explicit gateway-client and OAuth public-metadata-adapter selectors,
Save, explicit `Discover tools`, and separate Connect/Reconnect actions. Avoid an
arbitrary header-JSON editor.

Save first creates the exact connection and host-owned custom source brane plus
typed relation through their separate commands, then loads
`GET /api/v1/agent-tool-remote-sources/{source_id}/remote-client-options` and
requires the user to select a Core-issued opaque client binding. Even one
compatible option is not auto-selected. A separate source-binding save calls
`PUT /api/v1/agent-tool-remote-sources/{source_id}/remote-client-binding` with
the immutable client-options snapshot and expected source revision. Catalog
discovery remains disabled until that binding is current; clearing uses
the matching `DELETE` route and visibly stales dependent profile selections.
After binding, show the separate Core-derived catalog-discovery requirement,
with explicit Authorize/Revoke controls, and an explicit `Discover tools`
action that creates one catalog operation. Authorizing discovery performs no network
request and grants no invocation. V1 has no connection-test capability, route,
or control: readiness is an honest local projection, while `Discover tools` is
the separate explicit, granted catalog network operation. Gateway MCP catalog
and invocation use `remote_mcp_strict`; host OAuth metadata
and token requests independently use `oauth_public_strict.v1`. Show them as
separate bindings and never let successful OAuth discovery rewrite the MCP
endpoint. For OAuth, first load
`GET /api/v1/connections/{connection_id}/authorization-consumers`, retain its
immutable snapshot, and require the user to choose the exact current opaque
consumer when more than one is present; sole availability selects none. Refresh
that list on source/provider/facet change and never infer the consumer id from a
label or prior tool row. Then load the separate Core-issued client-registration
option snapshot for the exact complete consumer binding, require an explicit
selection even when one record is compatible, and persist only its opaque
consumer id plus option id/snapshot through the consumer-addressed registration-
binding PUT. Only after that downstream selection is current may the Shell load
Core-issued public-metadata-adapter options constrained to that exact selection
and selected-record revision. Require explicit adapter selection even for one
compatible option; persist it through the matching PUT with those registration
revisions and show stale/zero/many reasons without fallback. In the MCP editor the
consumer is the complete remote-source binding; the same host-owned selector
for an OAuth-backed typed tool uses Core's opaque typed-capability consumer
binding containing its provider/artifact/package/contract-policy/profile and
`connection.authorization.oauth.protected_resource_compatibility.v1` facet-
digest parents. The UI never treats the connection as a unique consumer, and clear/
inspection address that same opaque consumer so multiple selections on one
connection cannot collide. Clearing that downstream selection mutates neither
the source/provider nor the registration. Offer Connect only when the adapter and
registration selections are current and the independently derived endpoint
projection/resource-endpoint binding passes. Registration record details are
inspection-only in the Web Shell. If absent, show `Client registration required` with the exact safe reason
and controlling-terminal CLI command guidance; never add a Web/HTTP registration
form or ask for a secret value, dynamic document, arbitrary callback, issuer,
or scope set.

All adapter, readiness, discovery, ceremony, operation, cancel/restart, and
disconnect requests use the consumer-addressed HTTP routes with that same opaque
binding. The Shell retains it with the focused editor/tab, rejects a returned
consumer mismatch, and never infers an authorization identity from the
connection alone.

Show connection lifecycle, MCP endpoint/catalog readiness, OAuth adapter,
registration selection, OAuth endpoint projection, resource/endpoint match,
network binding, and OAuth authorization as separate rows. Explain a closed
origin or path mismatch without printing sensitive endpoint diagnostics and
offer no bypass; an OAuth endpoint projection must equal the remote-MCP or
typed-provider projection exactly before Connect or token release.

On Connect/Reconnect, establish the consumer-bound OAuth presenter session and
retain its id/MAC key only in memory. Stage one calls the metadata-discovery
approval prepare route and presents only the exact resource, registration and
single-issuer constraint, deterministic metadata candidates, selected adapter/
public-network policy, bounded read count, and metadata-only risk/effect. An
explicit confirmation sends the phase-`metadata_discovery`
`connection.authorization.oauth.web_shell_presenter_proof.v1`; after Core
acknowledges `approved`, the Shell separately starts discovery. It follows the
operation's bounded revision long-poll and renders safe protected-resource
observation, complete canonical candidate-set, authorization-server
observation, unique issuer-selection, failure, or expiry states. It never opens
the browser during this stage.

Only after that exact issuer proof is current does stage two call the ceremony-
approval prepare route. Present a distinct dialog containing both metadata
documents, the complete candidate set and selected issuer, default scopes,
external browser navigation, credential-mutating code exchange, proposed same-
scope refresh maintenance, and the bearer-recipient non-reflection/response-
guard limitation, with exact risk/effect labels. A second explicit confirmation
sends a fresh phase-`browser_ceremony` Web proof; after Core acknowledges
`approved`, the Shell calls Start, whose atomic consumption may return the one-
shot URL. Neither approval, proof, idempotency key, or snapshot can satisfy the
other phase; the UI offers no combined confirmation and never constructs an
OAuth invocation, transport request, or generic permission. Dropped waits or
tabs do not infer denial; explicit dialog dismissal uses the phase's deny route.

Map the exact durable authorization states
`absent | authorizing | ready | refreshing | action_required | disconnected |
revoked | outcome_unknown` separately from the exact non-canonical readiness
overlay and from attempt presentation such as failed or cancelled.
Show a known quarantined exchange-superset or refresh scope change as
`action_required`; show malformed, ambiguous, or quarantine-uncertain scope
settlement as `outcome_unknown`. Never expose raw returned scopes or imply that
a refresh-time subset was accepted into a new generation.
Never infer provider revocation from local disconnect or an HTTP/OAuth error.
Deduplicate through the Core mutation lease/operation id so
two tabs display the same bounded owner rather than start competing ceremonies.
A popup-blocked flow shows `Open authorization` without creating another
attempt. Every Shell launch uses `noopener` and `noreferrer`, retains no opener,
and neither stores nor telemetry-captures the launch URL. The callback completion
page replaces its query-bearing history entry with the fixed local completion
path where the user agent permits it. While Core proves that the exact pending operation has not consumed
its code-exchange dispatch marker, show `Cancel authorization` and `Restart
authorization`. Cancel submits the expected operation/lease revision and
invalidates that attempt. Restart begins a wholly fresh stage-one approval and
discovery, then requires a wholly fresh stage-two approval before opening only
the newly returned URL; it reuses no proof, evidence generation, or authority.
Once the
exchange marker is consumed, hide those controls and show only bounded
Inspect/Reconcile guidance; a closed popup or impatient user never causes an
exchange replay. Ordinary HTTP reconnect reloads the same operation and lease
state. Restore focus to the initiating control. After successful
reauthorization, say `Connected. Rebind this profile, authorize its updated
requirements, then start a new turn.` No success path resumes the prior Run or
repeats its tool proposal. Disconnect may show `Waiting for current
authorization operation`; it claims completion only after proven local removal.
While explicit reauthorization has moved `ready -> authorizing`, show the prior
binding as retained but fenced and unusable. Return it to `ready` after a
proven pre-exchange no-effect cancel/failure only when Core reports that the
exact predecessor binding and credential revision revalidated; the Shell never
infers that fallback locally.
After a protected-resource 401/403, offer only the honest result: a trusted
typed no-effect outcome needs explicit Reconnect, profile rebind/regrant, and a
new Run, while an unproven effect opens uncertainty inspection. Never advertise
reactive refresh, scope step-up, or replay in v1.

Never render tokens, authorization codes, state, secret refs, callback query,
provider body, or sensitive endpoint diagnostics.

#### Live Agent updates and terminal receipts

Reuse strict `agent.activity.v1` for the first slice. Host-authored
`tool_started`, `tool_progress`, `tool_completed`, and `tool_failed` updates use
sealed labels and safe summaries. Engine-authored `reasoning_summary` may
explain `Slack needs reconnection; continuing without it`, but is never raw
chain of thought.

Treat verbosity as presentation only:

- Normal: milestones, fallback, user action, and failures;
- Detailed: safe progress, attempt ordinals, and elapsed duration; and
- Diagnostic: safe reason codes and opaque operation ids.

Do not send unknown event kinds to an old Shell. If later requirements need
structured retry/auth fields, negotiate `agent.activity.v2` additively.
Progress remains indeterminate unless a trusted total exists; after a threshold
show `Taking longer than usual` plus elapsed time, not a fake percentage.

Keep the existing tab spinner for queued/running/cancelling turns. Use strict
terminal precedence:

| State | Tab presentation |
| --- | --- |
| Terminal uncertain turn / outcome unknown | static `Uncertain` badge |
| Live Run waiting for trusted operation approval | static `Approval needed` badge |
| Active turn and Run | circular spinner |
| Completed turn with known tool limitations | static `Review` badge |
| Otherwise terminal | no indicator |

Turn state has precedence because an `outcome_unknown` turn deliberately leaves
its dispatch-fenced Move, Run, and Job unclosed. The Shell must not mistake those
preserved running records for active progress or spin forever.

An OAuth failure or authorization `outcome_unknown` before tool dispatch does
not suspend the first-version Run. It produces a known no-effect unavailable/
user-action observation, disables that tool, and lets unrelated work continue;
while it does, the spinner remains. After completion, the limitation receipt
offers connection repair, profile rebind/regrant, and a new turn. A `Review`
badge focuses that in-conversation receipt; it never starts OAuth or retries a
tool.

Render the final answer normally, followed by durable status. Successful
receipts may stay collapsed under `Tool activity`. Known limitations get an
amber `Completed with tool limitations` card. Unknown settlement says plainly:
`This may already have produced an external effect and was not retried.`
That unknown **tool-effect** item is not a receipt: the `Uncertain` badge opens
the separate function-tool inspection derived from the terminal turn and
unclosed Move/Run/Job. Terminal receipt UI reads only
`GET /api/v1/agent-sessions/{session_id}/turns/{turn_id}/tool-receipts`;
function-tool Run detail reads only
`GET /api/v1/agent-runs/{job_id}/function-tool-inspection`. Neither substitutes
the existing strict Run inspection route.

Use text plus color, respect `prefers-reduced-motion`, give spinners and badges
exact accessible labels, coalesce progress in one `aria-live="polite"` region,
announce a new material warning once, trap/restore dialog focus, and avoid
re-announcing historical warnings after refresh.

Expected Shell seams include:

- `shell/web/src/contracts/{agentic,onboarding,connections}.ts`;
- `bridge/{agenticClient,onboardingClient,connectionClient}.ts`;
- `host/systemProfilesController.ts`;
- `host/SystemRunProfileEditor.tsx` and `SystemRunProfilesPanel.tsx`;
- `host/SystemConnectionsPanel.tsx` and a focused MCP editor/authorization
  dialog;
- `modules/agentic/{module,view,rendering}.ts` and agentic styles; and
- `host/ShellCompositionWorkspace.tsx` and workspace styles for tab state.

Do not create a general schema-form framework or make transient activity the
source of terminal truth.

### Phase 10 — Opt-In Function-Tool Profile Activation

Do not place generic tools into existing profiles and do not auto-select every
installed tool. First prove one typed integration and one arbitrary MCP source
through explicit custom profiles.

Keep ADR-146's exact legacy global managed default unchanged for as long as old
Shell compatibility is promised. The new function-tool preset family is
strictly opt-in: a current Shell or CLI may create, edit, authorize, and
explicitly select one of its profiles, but no new-family HTTP route, CLI command,
migration, or startup repair may promote it to the legacy global default or
rewrite that default. Passing the disposable integrated rehearsal proves the
opt-in path only. A future global-default promotion would end or version this
compatibility promise and therefore requires a separate explicit architecture
decision, surface negotiation, migration, and owner approval; it is not a
latent Phase-10 implementation step.

## Failure And Recovery Matrix

For every row with a known settled tool outcome after Move creation, the Move
completes and the observation carries semantic success or failure. Exhaustive
alias/argument/grant/budget/approval failures before Move creation create only a
rejection fact and safe observation. A lifecycle/host-integrity fault uses
`MoveState.FAILED` only when no effect crossed the fence; tool-effect uncertainty
takes precedence and leaves the Move, Run, and Job unclosed while terminalizing
the turn. Authorization-mutation uncertainty before tool dispatch is separate
and does not terminalize the turn.

| Condition | Dispatch/effect proof | Tool outcome | Run behavior | User-visible recovery |
| --- | --- | --- | --- | --- |
| Unknown alias, malformed JSON, invalid schema | no Move or dispatch | rejected proposal | Engine may repair within budget | safe live update; bounded rejected-proposal receipt |
| Mixed output or two or more proposals | no Move or dispatch | unsupported model response | reject whole response; bounded repair only | safe unsupported-proposal update |
| Required pre-Run delegation denied/expired/independently proven presenter loss | no Run or dispatch | no delegated authority | preparation remains unstarted | review the complete exact request set in a new preparation |
| Required per-operation approval denied/expired/independently proven presenter loss | no Move or dispatch | user action required, no effect | disable exact tool; Run may continue | exact trusted approval prompt on a later proposal/Run |
| Tool/provider/catalog drift before Move | no Move or dispatch | unavailable | quarantine tool; replan | refresh/repair profile for next Run |
| Typed contract-policy declaration missing, duplicate, stale, or mismatched with provider policy | no Move or dispatch | typed projection unavailable | disable exact tool; Run may continue | activate a complete matching steward/provider release and repair the profile |
| Drift at final currentness fence after Move creation | dispatch proven absent | failed observation; Move completes | Run may continue | refresh/repair profile for next Run |
| Per-selection Agent-use or leaf scope missing/revoked | no Move or dispatch | unavailable | disable exact tool; Run may continue | atomically authorize current preset requirements for next Run |
| Profile-level model-tools scope missing/revoked | no definition/result disclosure | profile unavailable | no tool-aware model call for that profile | authorize the exact profile-level requirement |
| V3 conversation-context scope missing/revoked | no conversation/artifact materialization | profile unavailable | no tool-aware model call or v2 fallback | authorize the exact v3 requirement |
| Source catalog grant missing/revoked | no discovery dispatch | catalog unavailable | existing stale selections remain visible but unready | authorize catalog scope, then explicitly discover |
| Source-only catalog caller absent/disabled/stale | no catalog dispatch | catalog unavailable | existing selections remain visible but unready; native tools unaffected | activate the exact caller release, reauthorize if needed, then discover |
| OAuth adapter/registration selection missing or stale | no OAuth/tool dispatch | temporarily unavailable/drifted | tool disabled; Run may continue | explicitly select adapter/registration or register through controlling CLI; repair profile |
| OAuth endpoint projection differs from tool destination, or resource path is not equal/descendant | bearer release and dispatch proven absent | resource/endpoint binding unavailable | disable exact tool; Run may continue | repair connection/registration/profile; no override or token release |
| OAuth expired, unusable refresh, or provider-proven revocation | no tool dispatch | user action required | tool disabled; Run may continue | reconnect, rebind/regrant profile, start new turn |
| Explicit reauthorization from `ready` begins | new protected-resource use fenced under mutation lease; predecessor retained but unusable | `authorizing` | dependent tool disabled; unrelated work may continue | complete both approval stages or cancel before exchange |
| Reauthorization cancels/fails with proven no exchange effect | no token request left | prior `ready` may return only after exact predecessor binding/credential and all parent currentness revalidate | no use until revalidation commits | inspect returned state; otherwise repair/reconcile |
| Pending discovery/ceremony cancelled or restarted before code-exchange dispatch | no token-request byte left | prior state retained/cancelled, or one wholly fresh two-stage attempt | no exchange replay; restart uses new approval records, phase proofs, evidence, state/PKCE/URL | cancel safely or review both fresh stages and continue |
| Cancel/restart requested after code-exchange dispatch marker | exchange may have occurred | request refused; inspect/reconcile current attempt | no replacement exchange or replay | inspect bounded status and reconcile; explicit later ceremony only after admitted settlement |
| Replacement ceremony from authorization `outcome_unknown` is cancelled, fails, or has a known scope-ineligible result | earlier credential mutation remains unresolved | authorization remains `outcome_unknown`; all predecessor/new quarantine retained | no binding publication or uncertainty erasure | closed reconciliation, committed admitted replacement, or proven disconnect only |
| Code exchange returns a canonical subset of presenter-approved requested scopes, or validly omits scope | exchange settlement known | subset, or approved request on omission, becomes exact granted set | publish exact binding and derive maintenance authority only for that set | connected with bounded granted-set status |
| Code exchange returns a known complete superset | credential response known and completely quarantined | authorization action required; no binding or maintenance authority | tool disabled; no exchange retry | reconnect through a new explicit ceremony |
| Proactive refresh returns the exact prior granted set, or validly omits scope, with every connection/profile/registration-selection+record/adapter/protected-resource-metadata/candidate-set/authorization-server-metadata/issuer-selection/network/resource-indicator/resource-endpoint/resource/issuer/principal binding unchanged | refresh settlement known; effective set and all bindings exactly equal | same-generation credential revision may publish | invoke once after full currentness reread | optional refreshing status |
| Refresh returns a known complete non-equal subset or superset | response known and completely quarantined | authorization action required; no current publication, new generation, binding, or maintenance authority | tool disabled; no replay | explicit reconnect/rebind/regrant, then a new Run |
| Exchange/refresh scope evidence is required but absent, malformed, or ambiguous, or complete candidate quarantine is uncertain after dispatch | credential mutation settlement unknown | authorization outcome unknown | quarantine known custody; disable tool; unrelated work may continue | local reconciliation or explicit reconnect; never retry/replay |
| Concurrent authorize/refresh/reconcile/disconnect | one shared lease owner | one bounded operation | competitors inspect/wait; no second writer | current operation shown |
| Rotating refresh may succeed but pointer CAS is lost | credential custody ambiguous | authorization outcome unknown | quarantine prior and candidate; disable tool; Run may continue | host reconciliation or explicit reconnect; no replay |
| Complete candidate lacks or mismatches its publication-eligible validation fact | publication authority absent | remains action required or authorization outcome unknown according to prior known state | no local CAS publication; tool disabled | preserve quarantine; reconciliation cannot synthesize the fact |
| OAuth effect provider omits, duplicates, stales, or mismatches its private result-sink commitment | dispatch evidence decides no-effect versus possible mutation | closed provider-integrity failure or authorization outcome unknown | no public private payload; no retry | inspect sanitized operation/reconciliation status |
| Bearer response equals the token or a fixed reversible wrapper | request may already have produced its independently classified effect | response blocked; only `credential_reflection_blocked` recorded; the guard hit itself leaves OAuth lifecycle and generation unchanged | atomically invalidate recipient acceptance; all dependent catalog/authorization-resource/provider/Agent/direct readiness non-ready; no projection, caller return, presentation, custody, or model release; refresh cannot restore readiness | static-Bearer MCP: fresh governed catalog/profile recipient acceptance; OAuth: complete the fresh two-stage reauthorization path, producing a new credential and authorization generation; then explicitly rebind/regrant; never simply retry |
| 401/403 from arbitrary MCP | no-effect not proven | no reactive refresh/replay/step-up | if tool dispatch may have occurred, terminal tool uncertainty | prominent warning; no retry |
| 401/403 with independent trusted typed no-effect proof | protected request was dispatched and its fence remains consumed; the typed contract proves no tool effect remains possible | known failed/action-required observation; Move completes; no reactive refresh/replay/step-up | exact tool stops; unrelated work may continue | explicit reconnect, rebind/regrant, and a new Run |
| Network failure proven before request bytes | no effect | unavailable/failed | bounded contract retry or replan | safe attempt progress |
| MCP response commitment mismatch or `proven_no_bytes_sent` after dispatch marker | possible effect takes precedence | tool-effect outcome unknown | terminal uncertain turn; Move/Run/Job unclosed | integrity warning and inspection; no retry |
| Typed read-only tool returns known failure | no external mutation | failed observation; Move completes | Run continues | durable limitation receipt |
| Typed tool returns a known failed settlement with confirmed effect | effect known to have occurred | failed observation; Move completes with `recovery=stop` | final response only; Core rejects every later tool Move | disclose the limitation; no replanning or further tool effect |
| MCP `isError=true` on unclassified call | partial effect not disproved | outcome unknown | turn uncertain; Move/Run/Job unclosed | prominent warning; no retry |
| Timeout/disconnect/cancel after possible tool effect | unknown | tool-effect outcome unknown | terminal uncertain turn; Move/Run/Job unclosed | inspect/reconcile externally; never replay; no terminal receipt |
| Timeout/crash/CAS loss after possible token mutation | credential mutation unknown, no tool dispatched | authorization outcome unknown | disable tool; unrelated Run work continues | local reconciliation or explicit reconnect; limitation receipt allowed |
| Result malformed/oversized after typed no-effect read | no effect by contract | failed observation | Run may continue | limitation receipt |
| Result malformed/oversized after unclassified effect | unknown | outcome unknown | turn uncertain; Move/Run/Job unclosed | warning; no retry |
| Malformed IPC, wrong ordinal, forged handle before effect | no tool effect | callback fatal | reap worker; fail Run | host-integrity diagnostic |
| Callback/integrity loss after possible effect | effect unknown | tool-effect outcome unknown | turn uncertain; Move/Run/Job unclosed | warning; no fabricated failure |
| One known no-effect tool failure, another succeeds | both known and first is recoverable `no_effect` | both Moves complete; mixed observations | completed with limitations | final answer plus honest receipts |
| Local disconnect while mutation owns lease | writer still bounded | disconnect waits/fences | no resurrection or second writer | current operation shown; disconnect commits only after proven deletion |
| Proven local disconnect | local custody removal known | authorization disconnected | future tool unavailable | Connect, rebind/regrant, then start a new turn |
| Provider-proven credential revocation | remote revocation known | authorization revoked | future tool unavailable | Reconnect, rebind/regrant, then start a new turn |
| Model claims success despite tool failure | host facts disagree | host receipts win | canonical state unchanged | limitation remains visible |

## Verification Plan

### Focused contract and architecture tests

Add tests for:

- exact ADR-117 registration and semantic-profile joining for
  `model.infer.tools.v1`, `model.infer.contextual_tools.v1`,
  `mcp.catalog.read.v1`, and `mcp.tool.invoke.v1`, including each named request/
  response and preservation of the existing
  `model.infer.authority_scope.v1` gate;
- exact `agent.run.tool_use.request.v1` /
  `agent.run.tool_use.response.v1` host-coordinator worker
  callback, fixed critical risk, Agent-package/context-v2/worker-facet
  compatibility, original Agent-provider caller/grant attribution, operation-
  affine frames, and proof that no manifest requires/provides entry, ADR-117
  package/provider/semantic/sidecar, plugin/runtime handler, provider-context
  loop, or generic invocation path exists;
- closed model requests/responses, whole-response rejection for two or more
  proposals or mixed output, duplicate-key canonical JSON, fixed MCP outer
  shapes, schema canonical material and request commitment; exact bounded
  ordered closed-string `tool_definitions` plus set digest and discriminated
  closed `tool_exchange`, exact static/package/per-call digest preimages,
  canonical-string-only schemas/arguments/structured results, and rejection of
  every open object/runtime definition getter/provider side channel; omission rather
  than null for optional ADR-117 response fields, the exact `text` /
  `canonical_json` / `text_and_canonical_json` result-content discriminator and
  its one-field/one-field/both-field presence rules, semantic presence rules,
  host-marker-consistent dispatch evidence, Run-bound inner validation,
  normalized schema bounds, and unsupported keywords/content;
- exact typed projection joining; deterministic identity-only request mapping;
  closed response field projection; forbidden selectors/content; and rejection
  of unregistered handlers or argument-dependent durable leaf authority;
  v1 eligibility only for secretless/local typed tools or typed tools whose
  direct connection-secret access is replaced by exact ADR-160 OAuth
  compatibility/profile/context, with no secret-name/header/Bearer inference,
  no legacy `ProviderInvocationContext` raw-response method, typed static-
  Bearer Agent tools deferred, and existing non-Agent direct calls unchanged;
- typed-policy admission only from an independent steward-authored
  `agent.tool.contract_policy.v1` staged with the exact package/request/
  response sidecars and a provider `agent.tool.policy.v1` whose non-null
  `contract_policy_digest` exactly matches it; remote-MCP null behavior;
  steward/provider atomic publication and activation/digest currentness;
  projection/binding/Agent-use-scope digest propagation; no same-sidecar or
  same-plugin-role circular baseline; risk/effect upward-only joins, retry
  reduction only from `pre_dispatch_only` to `none`, exact equality for every
  categorical field, and fail-closed behavior for missing, duplicate, stale,
  unknown, ambiguous, defaulted, or coerced policy material; explicit rejection
  when sidecar risk is below active-provider risk or sidecar effect is below
  the independent contract-steward floor;
- provider/model-specific `model.infer.tool_contract_compatibility.v1`
  selection, model-options currentness, and no name/catalog heuristic fallback;
- exact plugin and custom-brane remote-source origins, normalization and replay;
  exact connection-owner/declaration and required endpoint-setting-field
  activation checks; fixed `bearer_token` requirement for `static_bearer`;
  endpoint-field projection digest currentness;
  independently selected remote-client binding; distinct catalog/invoke
  providers; immutable `agent.tool.remote_endpoint_projection.v1` construction;
  exact schema/secret/OAuth/dispatch-marker accessor affinity, one-dispatch
  enforcement and revocation; the source-only
  `ai.branespace.core.remote_tool_catalog_caller` manifest activation,
  replacement, disablement, grant and catalog-provider currentness with no
  runtime/stewardship/invoke authority or native-tool coupling; and trusted
  OAuth client-registration joining;
- profile selection by binding id plus aggregate tool-options snapshot;
- no ambient capability registry, provider selector, or generic HTTP invoke;
- v1 contract/profile/worker byte and behavior compatibility;
- exact `agent.run.tool_use.authority_scope.v1` plus matching text/contextual
  single profile-level model-tools authority, conjunctive
  `agent.run.conversation_context_egress_authority_scope.v3`, acyclic
  `saved_profile_tool_binding_set_digest` derivation, v2 non-substitution,
  `agent.tool.policy.v1`, persistent authorize/revoke behavior, exact blast
  radius, and grant/operation-approval separation;
- the delegated-leaf caller exception and one-use
  `agent.run.tool_leaf_consumer_requirement.v1` plus
  `agent.run.tool_invocation.operation_seal.v1`, including exact Agent worker-
  facet opt-in, Run/profile/binding/package/source commitments, exclusion from
  the saved binding-set root, creation only after durable scopes and exact Run/
  worker binding but before definition disclosure/proposal admission, no
  dependency on approval/Move/intent/invocation seal, intersection with every ordinary provider/runtime/
  policy/scope/grant check, seal commitment, and no substitution or reissue
  after possible dispatch;
- mandatory arbitrary-MCP per-operation approval with Core-rendered arguments,
  exact read-only typed pre-Run delegation over fully materialized requests,
  allowance request-ordinal matching, presenter denial/expiry/loss/
  noninteractive behavior, and proof that either approval cannot create a leaf
  grant; exact `agent.run.tool_operation_approval.v1` field closure and
  `prepared -> approved -> consumed` separation, private argument custody,
  presenter-session affinity, expiry/revocation, Web-only memory-key/MAC
  `agent.run.web_shell_tool_operation_presenter_proof.v1`, null-Web-proof CLI
  branch, bearer/idempotency non-consent, and atomic approved-record consumption
  with budget reservation, Move, intent, and invocation seal;
- successful private result/transcript affinity, repeated ordered reconstruction
  under fresh disclosure ordinals and
  `agent.run.tool_result_release.v1` seals, transcript budget/lifetime erasure,
  and no reorder/duplicate/substitute/cross-Run resolution;
- dedicated `model.infer.tool_result.untrusted.v1` and
  `model.infer.tool_observation.untrusted.v1` framing, with no material/frame
  readable by the Engine and no remote text in a known-failure frame;
- known semantic success/failure completing the tool Move while
  `MoveState.FAILED` remains lifecycle/host-fatal;
- pre-Move rejections producing no Move, final-fence no-effect drift completing
  the created Move, a trusted typed post-dispatch no-effect proof preserving
  the consumed dispatch fence while completing the Move, and no double
  classification;
- uncertain tool-effect turns preserving unclosed Job/Run/Move facts while
  authorization uncertainty continues unrelated work;
- replay of the canonical `connection.authorization.oauth.record.v1` brane,
  `connection.authorization.oauth.connection.v1` relation, and closed
  `kernel.connection_authorizations.oauth` event families without treating any
  mutable lifecycle, operation, lease, pointer, quarantine, or readiness table
  as truth;
- atomic publication/currentness of the
  `connection.authorization.oauth.public_metadata_adapter.v1` facet and its
  `connection.authorization.oauth.public_metadata_runtime.v1` callable,
  including explicit snapshot selection and currentness of the standard
  profile's no-quirks contribution with no sole-option fallback;
- separate package/provider/sidecar/scope admission for all four OAuth effects,
  exact risk/effect values, ADR-034 generic-path rejection, one-shot initiator
  versus refresh-caller branches, the five-field refresh grant versus unchanged
  generic three-field grants, dedicated invocation/trace facts with fixed no-
  payload booleans and no reinvocation on trace failure, one-use/
  affinity/currentness/replay rejection for all four operation seals, and
  minimum-only `connection.authorization.oauth.effect_context.v1` release;
  closed metadata-only public ADR-117 request/responses for all four effects,
  exactly one nonserializable
  `connection.authorization.oauth.effect_result_sink.v1` private wrapper and
  opaque commitment, fixed `private_payload_serialized=false`, and fail-closed
  missing/duplicate/stale/mismatched sink-response pairs;
- complete contract-leaf export and validation of all four OAuth ADR-117
  contract/semantics/request/response families, the typed protected-resource
  policy and dispatch-marker shape, universal bearer-response guard and
  response-admission shape, Web presenter-proof validator, and the protected-
  resource compatibility facet; exactly one sealed RFC 8707
  resource value in authorization, code-exchange, and every refresh request;
  unsupported-provider non-readiness; required metadata advertisement of
  `authorization_response_iss_parameter_supported=true`; and unique exact RFC
  9207 `iss` handling on success/error callbacks after locate-only state lookup
  but before state/code/error consumption;
- deterministic metadata discovery and issuer selection: complete RFC 9728
  `authorization_servers` preservation, canonical order invariance, duplicate-
  after-canonicalization rejection, zero/multiple/conflicting/stale protected-
  resource or authorization-server document rejection, exact registration-
  issuer intersection, authorization-server `issuer` equality, and required
  RFC 9207 advertisement; both content-free approval-record state machines,
  their non-interchangeable `metadata_discovery | browser_ceremony` Web proofs,
  null-proof CLI branches, and separate atomic record consumption with finite
  discovery versus browser-launch reservations;
- code-exchange effective-scope derivation from the canonical returned set or
  presenter-approved request on valid omission; accepted-subset exact grant
  publication; refresh derivation from returned or prior-on-omission scopes;
  equality-only same-generation refresh publication only when connection,
  profile, registration selection/record, adapter, protected-resource metadata,
  complete candidate set, authorization-server metadata, issuer-selection,
  network, resource indicator/endpoint, resource, issuer, and principal are
  unchanged; complete-candidate
  quarantine plus `action_required` for known supersets or refresh-time
  non-equal subsets; `outcome_unknown` for required missing/malformed/ambiguous
  evidence or uncertain quarantine after dispatch; and no code-exchange retry,
  guessed scope, refresh-time generation minting, or maintenance authority;
- first-party OAuth encoding/parsing versus host
  `connection.authorization.oauth.effect_transport.v1` ownership, including
  exactly four sealed transport operations, dispatch-marker uncertainty, and
  rejection of caller-selected URL/method/header/proxy/redirect/retry behavior;
- typed-provider ownership/admission and one-use
  `connection.authorization.oauth.access_token_release.operation_seal.v1`
  consumption through
  `connection.authorization.oauth.protected_resource_context.v1`, with no
  refresh/client/vault/selector access, exact-instance/cross-plugin exception
  enforcement, exact downstream context commitment to connection and
  authorization bindings plus resource-indicator and resource-endpoint-binding
  digests, exact provider/runtime/context/seal binding of the orthogonal
  `oauth_protected_resource_strict.v1` policy without widening
  `agent.tool.policy.v1`, one-use pre-token dispatch marker, canonical-target/request-
  digest validation, public DNS/IP currentness, opaque approved-address binding,
  TLS-hostname preservation, no proxy/DNS fallback/redirect/Bearer forwarding,
  conservative post-marker uncertainty, exact one-use
  `admit_protected_response(bounded_response_bytes)` affinity, opaque raw-
  response handle, post-provider normalized scan and final host-only response-
  admission digest while the use fence remains held, settlement invalidation, and no false
  claim that an already copied bearer value was revoked;
- universal `connection.bearer_response_guard.v1` admission for OAuth-backed
  direct typed, OAuth-backed typed Agent, and static/OAuth-bearer MCP catalog/
  invoke responses before any
  raw or normalized persistence, log/trace/activity/receipt, Shell/CLI/caller
  presentation, result custody, definition, or model frame; exact operation-
  affine raw/normalized admission digest, exact/wrapper match payload
  unreachability and `credential_reflection_blocked`, atomic acceptance-
  revision invalidation and non-readiness across every dependent catalog/
  authorization-resource/provider/Agent/direct join before later release,
  exclusion of guard/acceptance revisions from the OAuth authorization-binding
  preimage, proof that guard invalidation alone leaves the OAuth generation
  unchanged, proof that OAuth repair requires fresh two-stage reauthorization
  and a new generation, proof that static-Bearer MCP repair uses fresh governed
  catalog/profile recipient acceptance, and proof that routine refresh cannot
  restore that independent readiness; no simple same-credential/source/provider/
  generation retry, explicit rebind/regrant after repair, guard non-inference
  about effect/retry,
  hostile-recipient gating, and no arbitrary-MCP sanitizer claim; for the MCP
  context specifically, the gateway receives only a raw-response handle and
  Core alone joins the post-response normalized digest into the final host-only
  admission state;
- exact source-plugin ownership, digest/currentness, immutable derivation, and
  replacement behavior for
  `connection.authorization.oauth.client_registration_declaration.v1`, plus
  registration-brane event replay, local-operator-only source relation, no
  invented plugin connection-type relation, manifest-digest-free declaration
  preimage plus downstream activation-enriched provenance, single superseding
  `published`-event replacement with stable plugin/local slot digest, exact
  null-or-matching predecessor id+digest, per-slot expected-current validation,
  no paired retire event or dual-current prefix within a slot, independent
  currentness across slots, standalone-retire-only `.retired` targeting the
  exact current record in one slot, and
  closed origin provenance; both declaration and validated record carry the
  fixed `rfc8707_single_resource` and `rfc9207_required` fields, whose drift
  invalidates option/selection currentness;
- explicit snapshot-fenced `remote_mcp` and `typed_capability` registration-
  selection variants, including the typed compatibility-facet parent, sole-
  option non-selection, acyclic independent parents and exact resource-
  indicator-before-endpoint/binding construction,
  exact endpoint-projection equality, downstream resource-endpoint binding,
  HTTPS origin/path-segment rules, network-binding commitment to the single-
  resource indicator, required issuer-response mechanism, registration
  selection/record and resource-endpoint digest, and revalidation before bearer
  release and dispatch, including token-for-resource-A rejection at endpoint B;
- publication ordering and replay for
  `connection.authorization.oauth.credential_candidate.validation.v1`, its
  complete metadata-only commitment, absence for every ineligible/ambiguous/
  drifted candidate, and reconciliation branch-two refusal without a
  preexisting exact fact or when any original precondition no longer holds;
- complete private credential-bundle validation including the resource-
  indicator digest, per-authorization all-generation custody-inventory replay,
  reservation-before-write, evidence-only deletion transitions, and disconnect/
  connection-delete refusal until every non-deleted entry is proven removed;
- explicit `ready -> authorizing` reauthorization under the mutation lease,
  immediate protected-resource-use fence and durable predecessor retention,
  plus return to `ready` after proven pre-exchange no-effect cancellation/
  failure only when the exact predecessor binding, credential revision, and all
  parents revalidate;
- known physical-actuation and regulated-financial capability rejection in v1,
  with arbitrary-MCP warnings granting no such recognized authority; and
- callback/session fatality remaining exact for every other role/profile.

Likely suites include existing agent worker semantic-protocol/host-session,
sequential terminalization, native-tool terminal facts, capability contract,
plugin runtime, provider failure, connection boundary, and repository ADR
tests, plus focused siblings for generic tools and OAuth.

### OAuth and MCP fault injection

The disposable server/issuer must deterministically produce:

- malformed, truncated, duplicate-key, oversized, and schema-invalid tool data;
- instruction-like/malicious descriptions, progress, text results, and JSON
  results that must remain bounded untrusted evidence;
- stale catalogs, pagination drift, duplicate tools, list-changed during Run,
  and silent server semantics drift without `list_changed`;
- slow/no progress, progress spam, deadline, cancellation before and after
  dispatch, and lost response after a recorded mutation;
- stale/substituted schema material, request-commitment mismatch, dispatch
  marker replay, provider `proven_no_bytes_sent` claims before and after marker
  consumption, and correlated remote failures that do not prove no partial
  effect;
- remote OAuth MCP marker/refresh-CAS races in both orders, with marker-first
  credential-revision use-fence acquisition before token release, no request
  byte before marker and fence, refresh exclusion through known settlement, and
  preserved fence after crash or uncertainty;
- 401 with proven rejection, 403 insufficient scope, 429, TLS/DNS/connect
  failure, invalid OAuth metadata, issuer/resource mismatch, callback replay,
  state/PKCE failure, and expired attempt;
- absent, malformed, canonical-duplicate, reordered, empty, conflicting, or
  multiple-success RFC 9728 protected-resource evidence/candidate sets;
  zero/multiple/stale authorization-server documents, registration-issuer
  intersection failures, metadata `issuer` mismatch, and missing/false RFC 9207
  support advertisement, with no browser URL or stage-two approval before one
  exact current issuer-selection proof;
- missing, duplicate, altered, or provider-unsupported RFC 8707 resource values
  across authorization/code-exchange/refresh requests, plus missing, duplicate,
  malformed, unsupported-metadata, or wrong RFC 9207 `iss` on both success and
  error callbacks after locate-only state lookup but before state/code/error
  consumption;
- code-exchange scope omission, equal set, valid subset, known superset,
  malformed/ambiguous evidence, and quarantine failure after dispatch; refresh
  scope omission, exact equality, non-equal subset, superset, and uncertain
  quarantine; with exact action-required versus authorization-unknown outcomes
  and proof that neither code exchange nor uncertain refresh is repeated;
- public-to-private DNS rebinding, forbidden IP classes, Host/TLS mismatch, and
  same- and cross-authority redirects for unauthenticated/static-bearer MCP and
  OAuth traffic, tested under distinct `remote_mcp_strict` and
  `oauth_public_strict.v1` bindings with cross-policy substitution rejected;
- typed bearer data-plane IP literal/forbidden/mixed/changed/empty DNS cases,
  stale or reused approved-address binding, TLS-host mismatch, ambient proxy or
  DNS fallback, every 3xx, Authorization forwarding, target/request-digest
  substitution, second request, and crash after the one-use marker under the
  independent `oauth_protected_resource_strict.v1` policy;
- exact bearer and every acceptance-frozen reversible-wrapper reflection in
  both raw and normalized text/canonical JSON across OAuth-backed direct typed,
  OAuth-backed typed Agent, and static/OAuth MCP catalog and invoke responses;
  mismatched response-admission
  digests, second admission, and provider bypass; payload unreachability before
  every persistence/log/activity/receipt/Shell/CLI/caller/custody/model sink;
  atomic recipient-acceptance invalidation before any later bearer release;
  non-readiness of every dependent catalog/authorization-resource/provider/
  Agent/direct join; refusal of same-binding retry; static-Bearer MCP fresh
  catalog/profile acceptance versus OAuth fresh two-stage reauthorization with
  a new generation, followed by rebind/regrant; hostile-recipient denial; and proof that guard
  rejection never supplies no-effect or retry authority;
- exact MCP endpoint-path binding, query/user-info/fragment/IP-literal rejection,
  teardown coverage, proxy/DNS-fallback prohibition, observed-catalog readiness
  expiry, and later refresh/list-change revalidation;
- OAuth adapter option zero/one/many behavior, explicit sole-option selection,
  the standard profile's explicitly selected no-quirks contribution, atomic
  facet/runtime publication, pure membrane input/output, currentness drift at
  every revalidation point, and no fallback/invented endpoint;
- registration option zero/one/many behavior for both `remote_mcp` and
  `typed_capability`, exact consumer discrimination, stale independent parents,
  and no sole-option default; endpoint-projection disagreement; cross-origin,
  sibling-prefix, encoded-path, query/fragment, and redirect cases; and an
  explicit token-for-resource-A-to-endpoint-B attempt rejected before bearer
  release and again before dispatch;
- plugin-declared and controlling-terminal operator registration publication,
  closed client-auth/scope rules with only the fixed `default` derivation
  policy, ordinary HTTP/Shell inspection-only behavior, and missing-
  registration readiness;
- rotating refresh tokens with concurrent callers;
- missing, duplicate, stale, wrong-operation, wrong-effect, or mismatched
  `connection.authorization.oauth.effect_result_sink.v1` submission/public
  commitment; attempted private wrapper serialization; and proof that the
  closed public response always has `private_payload_serialized=false` while
  post-dispatch uncertainty follows dispatch evidence;
- private `os:_oauth...` bundle custody with no fallback/leak; exact private
  effect/protected-resource contexts and all five one-use OAuth seals; shared
  mutation-lease contention across all writer kinds; every four-branch
  reconciliation result; vault write success plus database CAS loss with prior and candidate
  bundles quarantined; presence/absence and field mismatch of the exact
  credential-candidate validation fact; exact resource-indicator digest in each
  credential revision; all-generation custody inventory state/replay; refresh
  response loss; connection disable/delete during refresh; late callback;
  incomplete/uncertain deletion; local disconnect versus provider-
  proven revocation; and Core crash at each boundary;
- explicit reauthorization from `ready`, concurrent protected-resource use
  losing to its mutation fence, durable predecessor retention, proven pre-
  exchange cancel/failure returning to `ready` only after exact predecessor
  revalidation, and all drift/unknown branches refusing that restoration; and
- proof that uncertain effects and refreshes are never automatically replayed,
  neither typed nor arbitrary-MCP 401/403 triggers reactive refresh, scope step-
  up, or replay, arbitrary MCP never gains no-effect authority, and
  authorization uncertainty never becomes a terminal tool-effect receipt.

### Surface tests

HTTP tests cover authority-before-input, exact no-body/query rules, idempotency,
custom-source brane/relation commands, aggregate snapshot conflicts, source-
level catalog grant isolation, atomic preset `authorize-all`, model-versus-
context-versus-selection grant blast radius, acyclic tool-set root derivation,
per-requirement revoke revisions,
pagination/correlation, no-store, callback security headers, callback query log
redaction, strict response unions, the exact 200/404/401/503 feature probe,
separate legacy/new preset and inspection routes, old-client compatibility, and
no secret/raw payload leakage. Initial challenge tests cover the complete
materialized read-only request set, v3 context requirement, exact delegation
allowance, denial/no-presenter with no Run, and unchanged old variants.
Operation-approval route tests cover one pending challenge, bounded Core-
rendered arguments plus matching commitment, opaque snapshot/expected
generation, monotone revision and bounded long-poll timeout/wakeup, reconnect
from an earlier revision, challenge settlement/expiry/Run-terminal wakeup, two
concurrent viewers, approve/deny/expiry/idempotency, explicit dismissal-as-deny
acknowledgement, independently proven presenter loss, waiter/tab/process
disconnect leaving the challenge pending, command-authority-before-query
parsing, no unknown activity-v1 kind, and no Move before the approved record is
atomically consumed. Presenter-session tests cover one-time no-store bootstrap,
memory-only key custody, Origin/MAC/phase/nonce/expiry checks, replay and cross-
session rejection, bearer/idempotency non-consent, CLI null-Web-proof parity,
and transport disconnect without inferred presenter loss. Remote-client
and catalog routes prove that two source bindings sharing one connection retain
distinct client, grant, and catalog state. Remote-client route tests cover zero, one, and
multiple compatible choices; immutable page snapshots; explicit select/clear;
sole-availability non-selection; stale source revisions; and profile binding to
the exact selected client. OAuth route tests cover bounded authorization-
consumer discovery, mandatory consumer addressing, cross-connection rejection,
and two consumers sharing one connection without registration/adapter/ceremony/
status/operation collision; registration-option snapshots, explicit selection/
clear for both closed variants, no sole-option default, typed compatibility-
facet currentness, and acyclic parent conflicts; adapter-option snapshots only
after registration, explicit sole-option selection, and exact parent
currentness; endpoint/resource-binding readiness and
safe mismatch reasons; distinct metadata-discovery and browser-ceremony
approval-record prepare/decision/consume routes and phase-bound Web proofs;
metadata-only first stage, bounded revision wakeups, complete candidates and
unique issuer proof before stage-two preparation, no browser URL before stage-
two consumption, competing mutation-lease owner inspection, registration
inspection-only, no public reconciliation branch selector, pre-exchange cancel
and wholly fresh two-stage restart, callback fence
loss after cancel, post-exchange cancel/restart refusal with reconciliation and
no replay, exact risk/effect display, dedicated `local.http` initiator admission,
no generic effect envelope exposure, callback query-history replacement where
supported, inventory-complete proven disconnect semantics, and safe
`bearer_recipient_repair_required` projection after atomic acceptance
invalidation with no rejected payload or retry route.

CLI tests cover help text and prove forbidden code/token/redirect/secret-value
arguments do not exist; only the controlling-terminal registration command
accepts its bounded public issuer/resource/scope constraints; custom-source
events; aggregate snapshot; isolated catalog grant; atomic authorize-all;
model/v3-context/leaf blast-radius presentation; and opaque per-requirement revoke
commands; live safe activity on stderr and final output only on stdout;
remote-client option snapshots plus explicit select/clear with no sole-option
default; OAuth consumer snapshots and mandatory consumer addressing;
registration publication plus option/select/clear for remote and typed consumers
before constrained OAuth adapter listing/selection; resource-endpoint readiness without raw
endpoint diagnostics; exact Core callback use; separate
`authorization-discover` and `authorize` controlling-terminal confirmations,
null Web-proof branches, exact stage-specific risk/effect fields, complete
candidate/issuer evidence before browser launch, and `local.cli` initiator;
writer-operation inspection; exact pre-Run allowance presentation;
per-operation tool approval with rendered arguments and no-TTY fail-closed
behavior plus revision-long-poll attachment/reconnect; browser/no-open flows;
pre-exchange authorization cancel/wholly fresh two-stage restart and post-exchange refusal;
browser launch with no opener/referrer and callback query-history replacement;
guard-hit status with no payload/retry, static fresh catalog acceptance versus
OAuth fresh two-stage generation, and mandatory profile rebind/regrant;
receipt versus
tool-uncertainty exit semantics; and
unchanged old command snapshots.

Shell interaction tests cover the exact compatibility probe; merged legacy/new
profile lists; profile creation refresh; aggregate snapshot conflict; stale
selection; atomic preset authorize-all and individual revoke; isolated catalog-
grant authorize/revoke and explicit discovery; unavailable OAuth registration;
v3 conversation-context grant display and exact pre-Run delegation review;
remote-client zero/one/many option presentation with explicit selection and
snapshot conflict; custom-source brane/relation lifecycle; connection then
source-binding Save before Discover; HTTP/Shell authorization-consumer snapshot
discovery and refresh; registration option zero/one/many selection for exact
consumer bindings before constrained OAuth adapter zero/one/many selection,
inspection with controlling-CLI guidance, and resource/endpoint mismatch
readiness; memory-only OAuth presenter bootstrap, metadata-discovery approval
and bounded evidence wakeup, then a distinct candidate/issuer-bound browser-
ceremony approval with phase-proof non-substitution and no early URL;
popup blocking; pre-exchange Cancel/Restart with wholly fresh two-stage terms, post-exchange
Inspect/Reconcile-only presentation, and two-tab shared-lease operation display;
reconnection plus explicit profile rebind/regrant without same-Run resume;
disconnected versus provider-revoked versus authorization-reconciliation;
mandatory MCP per-operation rendered-argument approve/deny/expiry/presenter-loss behavior;
approval revision wakeup/timeout/reconnect and hidden-tab attachment without a
new activity-v1 kind; explicit dialog dismissal as acknowledged denial while
tab/waiter loss remains pending until denial, proven ineligibility, or expiry;
universal bearer-response guard status without reflected payload, including
static/OAuth catalog source non-readiness, all dependent readiness invalidation,
hostile-recipient disabled state, static-Bearer MCP fresh catalog/profile
acceptance versus OAuth fresh two-stage reauthorization/new generation, and
explicit rebind/regrant with no retry control;
`noopener`/`noreferrer` launch and callback-history replacement; absence of any
v1 connection-test control;
activity filtering; malicious remote display/result content; slow-tool display;
reusable ordered transcript disclosure; final answer plus known receipts;
browser refresh reconstruction; uncertain-turn badge reading inspection rather
than a fabricated receipt; authorization uncertainty remaining an ordinary
limitation; precedence over deliberately unclosed Run state; reduced motion;
focus; and coalesced accessible announcements.

### Disposable integrated rehearsal

After each slice passes independently, run one fresh-home rehearsal with real
Core HTTP, Web Shell, CLI, the deterministic typed tool, loopback MCP server,
fake OAuth issuer, and tool-capable OpenAI/Ollama adapters as available. Cover:

1. normal typed and MCP calls, including two later stateless model calls that
   reconstruct the same ordered transcript under distinct release seals;
2. malformed model arguments followed by bounded repair and a multi-proposal
   response producing no dispatch;
3. exact read-only typed pre-Run delegation over a fully materialized request
   set, plus denial/no presenter proving no Run was created;
4. mandatory arbitrary-MCP operation approval with every argument rendered,
   including denial/no presenter with no Move or dispatch and later explicit
   approval, delivered through revision-based bounded wakeup rather than
   activity inference;
5. MCP schema/argument request commitment and host dispatch-marker behavior,
   including contradictory response evidence becoming uncertainty rather than
   fabricated no-effect settlement;
6. expired OAuth followed by a completed turn with limitation, a metadata-only
   discovery approval and unique issuer proof, a distinct browser-ceremony
   approval, explicit reconnect, profile rebind/regrant, and success in a new
   turn;
7. one explicitly recoverable known-no-effect tool failure followed by another
   successful tool, plus a separate confirmed-effect failure proving only a
   final answer and no later Move are admitted;
8. ambiguous token rotation producing authorization `outcome_unknown`, prior/
   candidate quarantine, continued unrelated work, and exact local
   reconciliation without replay;
9. cancellation before code-exchange dispatch followed by one wholly fresh
   two-stage restart, plus refusal of cancel/restart after possible exchange
   dispatch with no second token request;
10. ambiguous tool effect producing durable turn `outcome_unknown` across Core
   restart while Job, Run, and Move remain unclosed and no terminal receipt is
   manufactured;
11. exact and fixed-wrapper bearer reflection across catalog and result paths
   becoming unreachable under the universal guard with no payload in any
   projection/presentation/model path, atomic dependent-readiness invalidation,
   no inferred retry, static-Bearer MCP fresh catalog/profile acceptance versus
   OAuth fresh two-stage reauthorization/new generation, and explicit
   rebind/regrant, plus one private OAuth effect result crossing only the one-use
   sink into host custody;
12. malicious MCP descriptions/results remaining in their untrusted frame and
   unable to alter role, routing, grants, or policy; and
13. identical safe known-receipt and unknown-inspection meaning in Shell, HTTP,
   and CLI.

Inspect events, Moves, grants, connection authorization, vault references,
logs, activity, receipts, browser history, and process output for forbidden
content.

During R&D use the smallest focused commands, for example:

```sh
python -m unittest <focused.module> -v
python -m ruff check <affected-paths>
python -m ruff format --check <affected-paths>
python tools/repository/architecture_guard.py --check
npm --prefix shell/web run test:interaction -- <focused-test>
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Update `test-tiers.toml` identities, counts, and digests once after the test
inventory stabilizes, not after each R&D edit.

## Compatibility Matrix

| Combination | Required behavior |
| --- | --- |
| Old Core + old clients/profiles | unchanged |
| New Core + old Shell | legacy preset/inspection routes and legacy global default never emit or select new-family discriminators; activity v1 remains valid; new controls are absent |
| Old Core + new Shell | exact options probe returns 404; controls say Core upgrade required, never empty catalog |
| New Core + old Engine/provider | old profiles only; no implied tool compatibility |
| Typed Agent provider directly requires an ADR-074 connection secret | ineligible in v1 unless exact ADR-160 OAuth compatibility/profile/context replaces direct access; secretless/local typed remains eligible, typed static-Bearer Agent use is deferred, and existing non-Agent direct calls are unchanged |
| Plugin advertises an `agent.run.tool_use` requires/provides entry or provider/handler | activation rejects it; tool use is the providerless host coordinator and worker callback, not ordinary manifest capability, ADR-117, or plugin runtime |
| Alternative exact Agent provider uses function tools | exact Agent-package/context-v2/worker-facet compatibility admits the host callback and the provider remains the attributed caller/grant holder; no dependency on `ai.branespace.core.agentic_engine` |
| Typed projection lacks/stales/duplicates its independent `agent.tool.contract_policy.v1`, or its provider sidecar digest mismatches | projection is ineligible; no provider-sidecar self-baseline or dispatch |
| Typed policy proposes a categorical mismatch/default/coercion or non-monotone risk/effect/retry change | projection is ineligible; no best-effort policy synthesis |
| Old Core + new tool facet | activation fails closed; no partial registration |
| Existing v1-v5 profile records | readable and never rewritten |
| New profile + unsupported model | explicitly unavailable; no text emulation |
| New profile + stale/missing model compatibility facet | unavailable; no model-name or catalog inference |
| Options from several sources | one aggregate Core snapshot fences all selected binding ids |
| Plugin source / custom source | normalized exact facet / brane+relation variants; impossible mixtures reject and revisions stale old bindings |
| Zero/one/many compatible remote clients | unavailable or explicitly presented; sole availability never selects; saved source/profile binds the exact chosen client |
| Catalog changes during Run | received invalidation quarantines the tool; absent notification proves nothing; no additions |
| Server silently changes an MCP tool | observed digest remains provenance only; conservative exact-server gateway authority governs |
| Per-selection Agent-use/leaf grant missing or revoked | exact dependent selection is disabled; shared leaf blast radius is Core-derived |
| Profile-level model-tools grant missing or revoked | all tool definition/result disclosure for that profile is blocked |
| V3 conversation-context grant missing or v2 supplied | context materialization and model call are blocked; history is not dropped and no old-profile fallback occurs |
| Eligible read-only typed tool without exact pre-Run allowance | Run is not created; no wildcard, predicate, or per-operation substitution |
| Arbitrary MCP proposal without a current approved per-operation record | no Move or dispatch; tool disabled for Run; unrelated work continues |
| Approval waiter/tab/process disconnect | does not prove presenter loss or settle; challenge remains revision-discoverable until acknowledged denial, independently proven ineligibility, or expiry |
| MCP request schema/commitment or response dispatch evidence mismatch | host marker wins; pre-marker mismatch is no effect, post-marker mismatch is tool uncertainty with no replay |
| OAuth MCP marker races refresh current-pointer CAS | marker loser releases no token/bytes; marker winner holds the exact credential-revision use fence through known settlement, and uncertainty preserves it |
| Catalog-read grant missing/revoked | no discovery; it grants no invocation and existing selection is not silently rewritten |
| Catalog caller absent, disabled, replaced, or stale | no catalog operation or snapshot reuse; native `ai.branespace.core.tools` stewardship remains independent; activation or source data alone grants nothing |
| Zero/one/many compatible OAuth metadata adapters | unavailable or explicitly presented; sole availability never selects; selected seal is revalidated through commit |
| OAuth source without trusted client registration | `client_registration_required`; plugin declaration or controlling-terminal operator ceremony only; no dynamic registration |
| Multiple authorization consumers share one connection | Core-issued consumer snapshot and mandatory opaque consumer address select exact registration/adapter/ceremony/operation state; connection alone selects nothing |
| OAuth package reaches ADR-034 generic invocation/trace | reject before provider load; only the dedicated initiator/caller envelope and sanitized effect trace are valid |
| Code exchange returns subset / validly omits scope | accepted canonical subset / presenter-approved request is the exact granted set; maintenance authority is derived only for it |
| Code exchange returns known superset | complete candidate quarantined; action required; no binding, maintenance grant, or exchange retry |
| Routine OAuth refresh | returned or prior-on-valid-omission effective scopes must exactly equal prior grants, and connection, profile, registration selection/record, adapter, network, resource-indicator/resource-endpoint, resource, issuer, and principal remain exact |
| Refresh returns non-equal subset or superset | complete candidate quarantined; action required; no publication, new generation, or maintenance authority |
| Exchange/refresh scope evidence malformed, ambiguous, missing where required, or not durably quarantinable after dispatch | authorization outcome unknown; tool disabled; no retry or replay |
| Protected-resource 401/403 | no reactive refresh, scope step-up, or replay; typed independently proven no-effect requires explicit reauthorization/new Run, otherwise tool uncertainty |
| Protected-resource dispatch with trusted typed no-effect proof | consumed dispatch fence remains consumed; known failure completes the Move and disables the exact tool without fabricating pre-dispatch evidence |
| Reauthorization or scope/principal/resource/issuer/registration/adapter/network change | new binding; explicit profile rebind and regrant |
| Refresh CAS loss after possible rotation | prior and candidate quarantined; authorization outcome unknown; exact tool disabled, unrelated Run work may continue |
| Tool-effect uncertainty after dispatch | terminal uncertain turn; Move/Run/Job remain unclosed; no terminal receipt |
| Local disconnect / proven provider revocation | distinct `disconnected` / `revoked` projections; both require a new turn after repair |
| Disconnect or connection delete with any non-deleted custody-inventory entry | no `disconnected`/removed-custody claim; retain the exact entry and unresolved state until vault deletion proof |
| Browser/SSE refresh | transient gap allowed; durable authorization operations and known receipts reconstruct; unknown tool effect comes from inspection and outranks stale running records |
| New function-tool preset exists while legacy compatibility remains | available only by explicit current-client selection; no new route, CLI command, repair, or migration promotes it to the legacy global default |

## Release And Rollout Boundary

This plan remains in R&D mode through the complete disposable rehearsal. Do not
repin plugin repositories, rebuild release artifacts, regenerate compatibility
locks, or create canonical qualification evidence during the debugging loop.

Immediate rollout abort conditions are duplicate effects; missing or ambiguous
receipts; secret, argument, result, callback-query, or raw provider leakage;
authorization bypass; instruction-like remote content escaping its untrusted
frame; SSRF or authority-changing redirect/rebinding; refresh stampede or token
bundle cleanup before proof; old-client contract breakage; database integrity
failure; or automatic replay after uncertain settlement. Deactivate the new
profile/source, preserve evidence, and fix forward.

Release qualification requires all focused tests, architecture checks,
migration/crash recovery, compatibility matrix, external-effect uncertainty,
and the disposable integrated rehearsal to pass with no further source changes
expected. The owner must then review the exact qualification scope and expected
duration and explicitly approve entering release-qualification mode. Live
third-party MCP/OAuth testing remains a separate opt-in gate because it uses
real accounts, network disclosure, and potentially external effects.

## First-Implementation Definition Of Done

The implementation is complete only when:

- both Accepted ADRs and executable invariants agree with the runtime;
- `agent.run.tool_use` is a fixed-critical-risk host-owned coordinator,
  authority gate, and operation-affine worker callback, never an ADR-117
  capability/provider/sidecar or plugin/runtime handler; the original exact
  Agent provider remains the caller and grant holder through its exact Agent-
  package/context-v2/worker-facet compatibility, no ordinary manifest entry
  advertises the providerless host gate, and no callback-context loop or
  Agentic-Engine coupling exists;
- one typed integration and one arbitrary remote MCP source work through the
  same finite profile-bound host coordinator without cross-plugin imports;
- typed tools require exact steward-owned request/response projections; their
  durable leaf scope is fully derived before Run creation and projected result
  fields alone may reach the model; their policy begins with a complete Core-
  recognized base tuple from an independent activation-admitted
  `agent.tool.contract_policy.v1` whose digest is sealed in the projection,
  binding, and Agent-use scope and exactly matched by the provider
  `agent.tool.policy.v1`; the provider policy does not derive its own baseline.
  Sidecar risk below active-provider risk or sidecar effect below the contract-
  steward floor is ineligible; the subsequent join permits only upward risk/
  effect and stricter `pre_dispatch_only`-to-`none` retry, requires every other
  categorical field to match exactly, supplies no defaults or coercion, and
  never uses the provider sidecar as its own circular baseline;
- v1 typed Agent selections are secretless/local or replace direct connection-
  secret access with ADR-160's exact OAuth compatibility/profile/context. A
  selected typed provider that directly requires any ADR-074 connection secret
  is ineligible; Core infers no Bearer semantics from names/headers, adds no
  raw-response method to legacy `ProviderInvocationContext`, defers typed
  static-Bearer Agent tools, and leaves existing non-Agent direct typed calls
  unchanged;
- known physical-actuation and regulated-financial operations are ineligible in
  v1 and neither persistent grants nor operation approval manufacture their
  missing typed resource/principal/locking/limit authority; arbitrary MCP is
  warned conservatively without a claim that hidden effects are detectable;
- every tool-aware model is admitted only through exact
  `model.infer.tool_contract_compatibility.v1` evidence and current model
  options, never a name heuristic;
- a host-owned custom source persists through the exact brane/events/relation
  path and normalizes beside, but never fabricates, a plugin facet;
- every remote source uses an explicit snapshot-fenced gateway-client
  selection, and the exact client remains bound through source and profile save;
- OAuth registration selection is an explicit snapshot-fenced downstream join
  for either a closed remote-MCP or typed-capability consumer; the complete
  source/provider and independent registration remain acyclic parents, and
  sole availability selects nothing. The typed variant commits the exact
  protected-resource-compatibility facet, and HTTP, CLI, and Shell first obtain
  the opaque consumer from one bounded current snapshot and then address every
  registration, adapter, discovery, ceremony, status, operation, and disconnect action by
  both connection and consumer;
- catalog discovery additionally requires the active source-only
  `ai.branespace.core.remote_tool_catalog_caller`, its exact scoped grant, and
  current selected catalog provider; that inert caller has no runtime,
  stewardship, provider, or invoke authority and remains lifecycle-independent
  of native-tool stewardship;
- catalog and invoke remain distinct capability providers, and the one-
  operation remote context exposes only the normalized endpoint projection and
  exactly five operation-affine methods: schema, static-Bearer, OAuth-Bearer,
  dispatch marker, and conditional bearer-response admission, with
  one dispatch and settlement/uncertainty revocation. For OAuth MCP it commits
  the resource indicator, resource-endpoint binding, exact credential revision,
  and release seal; for either static or OAuth bearer it commits the same
  protocol-neutral guard and recipient-acceptance digests. The marker precedes token/bytes and atomically acquires the
  credential-revision use fence against refresh, which is held through known
  settlement and preserved through uncertainty;
- fixed outer canonical-JSON MCP contracts, schema material and request
  commitment, optional-field omission, response dispatch evidence, and Run-
  bound inner validation agree across provider, Core, worker, and tests;
- OpenAI and Ollama tool support is explicit per exact provider/model;
- every model response is assistant output, one proposal, or closed malformed-
  proposal evidence; mixed/multi-proposal responses dispatch nothing;
- every tool-aware model request carries only the exact ADR-117 bounded ordered
  closed `tool_definitions` and `tool_exchange` fields: schemas, dynamic
  arguments, and structured results are canonical-JSON strings, all bytes are
  covered by the fixed package/set/per-call digests, and no open object,
  provider-native call id, transient handle, runtime definition getter, or
  alternate side channel is eligible;
- arbitrary MCP always obtains one exact trusted-presenter approval after
  every validated argument is rendered and before Move creation; denial/
  expiry/independently proven loss creates no effect. Explicit dismissal is an
  acknowledged denial, while waiter/tab/process disconnect alone leaves the
  challenge pending and revision-discoverable. Core creates the content-free
  `agent.run.tool_operation_approval.v1` in `prepared`; a verified CLI TTY or
  one-use `agent.run.web_shell_tool_operation_presenter_proof.v1` under the
  Core-issued memory-only session key separately moves it to `approved`, while
  bearer/idempotency never acts as consent; only later
  Move admission atomically moves it to `consumed` with budget reservation,
  Move, intent, and seal;
- eligible read-only typed Run delegation contains only the presenter-approved
  fully materialized request set and matched ordinals in
  `agent.run.tool_delegation_allowance.v1`; denial or no presenter creates no
  Run;
- every admitted effect consumes one
  `agent.run.tool_invocation.operation_seal.v1` after its final currentness
  fence and exact Run-sealed
  `agent.run.tool_leaf_consumer_requirement.v1` join. The latter replaces only
  the Agent manifest's static leaf capability/package requirement, enters no
  saved binding-set root, is created after all durable scopes and exact Run/
  worker binding but before any definition disclosure or proposal admission,
  depends on no proposal/approval/Move/intent/seal, and cannot bypass provider/package/runtime/policy/
  scope/grant checks; a possible dispatch never receives a replacement seal;
- successful result material stays private in a reusable ordered Run transcript
  and reaches the model only as bounded untrusted projected text/canonical JSON
  under its exact model-tools grant, fresh disclosure ordinal, and one-use
  `agent.run.tool_result_release.v1` seal, which commits the matching bearer
  response-admission digest when required; `content_class` is the closed `text`,
  `canonical_json`, or `text_and_canonical_json` enum with exact field presence;
  known failures use the separate closed untrusted observation frame;
- malformed proposals and pre-Move admission failures create no tool Move;
  known no-effect failures after Move creation complete that Move with semantic
  failure and do not poison the Run, and trusted post-dispatch no-effect proof
  preserves rather than falsifies the consumed dispatch fence;
- a known failed settlement with `effect_certainty=confirmed` completes its
  Move with `recovery=stop`, permits final-answer construction only, and makes
  every later tool Move in that Run inadmissible; only an explicitly recoverable
  failed `no_effect` observation may replan within sealed budgets;
- `MoveState.FAILED` remains lifecycle/host-fatal only when no tool effect may
  have crossed the fence;
- every possible unknown **tool** effect terminalizes the turn, preserves the
  Job/Run/Move as unclosed, remains inspectable without a terminal receipt, and
  is never replayed;
- authorization `outcome_unknown` remains distinct: it quarantines prior and
  candidate credentials, disables the tool before dispatch, and permits
  unrelated work plus a known-no-effect limitation receipt;
- `agent.tool.policy.v1`, all exact authority scopes, aggregate option snapshots,
  atomic preset authorize-all, per-requirement revoke, and isolated explicit
  catalog-discovery grants are enforced end to end;
- one profile-level model scope and each per-selection Agent-use/leaf scope keep
  their exact grant and revoke blast radius, the independent saved-profile
  tool-set root is acyclic, and the conjunctive v3 conversation-context grant
  never falls back to v2; durable grants never replace operation approval;
- all MCP data-plane requests enforce `remote_mcp_strict`, all host OAuth
  metadata/token requests independently enforce `oauth_public_strict.v1`, all
  typed bearer data-plane requests enforce
  `oauth_protected_resource_strict.v1`, and no binding or successful check
  substitutes for another;
- every OAuth-backed direct typed, OAuth-backed typed Agent, and static- or
  OAuth-bearer MCP catalog/invoke response passes the exact
  `ai.branespace.core.connections`-stewarded
  `connection.bearer_response_guard.v1` before any raw
  or normalized projection, persistence, log/trace/activity/receipt, Shell/CLI/
  caller presentation, result custody, definition, or model frame. The matching
  response-admission digest is host-created and operation-affine; exact/wrapper
  reflection makes the payload unreachable, records only
  `credential_reflection_blocked`, atomically invalidates that recipient-
  acceptance revision, and makes every dependent catalog/authorization-
  resource/provider/Agent/direct readiness join non-ready before another
  release, without proving no effect, changing the OAuth authorization
  generation, or permitting retry. Guard and acceptance remain independent
  currentness parents rather than authorization-binding inputs, and routine
  credential refresh cannot make an invalid acceptance current. The guard hit
  itself leaves the OAuth generation unchanged. Static-Bearer MCP repair uses
  fresh governed catalog/profile recipient acceptance; OAuth repair instead
  completes fresh two-stage reauthorization and creates a new credential and
  authorization generation. Only that path-specific repair plus dependent
  rebind/regrant can clear the fence. Presenter and policy accept the exact
  recipient non-reflection TCB, hostile recipients are ineligible absent a
  reviewed typed sanitizer, and arbitrary MCP has none in v1;
- typed OAuth eligibility requires the provider-owned inert
  `connection.authorization.oauth.protected_resource_compatibility.v1` facet
  staged and revalidated with its exact provider/package/runtime; Agent-use and
  invocation seals commit resource-indicator, compatibility, and typed network-
  policy digests orthogonally, while OAuth MCP catalog/invoke scopes commit the
  resource indicator alongside their existing selection, authorization, and
  resource-endpoint fields but neither typed-only digest. None widens
  `agent.tool.policy.v1.network_policy_class` beyond `none | remote_mcp_strict`;
- OAuth uses explicit adapter-option selection/currentness, atomically paired
  public-metadata facet/runtime, the pure membrane, four separate effect
  packages/scopes and one-use seals, the dedicated initiator/caller invocation
  and trace path, correct risk/effect values, the minimum-only private effect
  context, host effect transport and one-use
  `connection.authorization.oauth.effect_result_sink.v1`, a post-exchange exact five-field refresh-
  maintenance grant, the standard profile's explicitly selected no-quirks
  adapter with no fallback, and private `os:_oauth...` bundles with no fallback;
- the OAuth contract leaf exports validators/types for all four exact effect
  packages as closed metadata-only requests/responses plus the typed protected-
  resource policy, dispatch-marker shape, bearer-response guard/admission,
  Web-proof validator, and compatibility facet; private parsed effect material
  crosses only the nonserializable result sink, the public response carries only
  its opaque commitment with `private_payload_serialized=false`, and missing/
  duplicate/mismatched pairs fail closed; authorization, code exchange, and every refresh bind exactly one
  RFC 8707 resource value end to end; and every success/error callback requires
  advertised RFC 9207 support plus one exact issuer value after locate-only
  state lookup and before sensitive callback consumption;
- Connect/Reconnect uses two distinct content-free approval-record state
  machines. Metadata discovery is prepared/presented/approved and atomically
  consumed with only finite metadata reservations; complete RFC 9728 candidates
  and one exact registration-constrained issuer are sealed before the separate
  browser ceremony is prepared. Only that second approved record may be
  consumed with browser launch/exchange scopes. Web decisions carry the exact
  phase-bound `connection.authorization.oauth.web_shell_presenter_proof.v1`;
  CLI records a null Web-proof digest; no transport/idempotency/raw Boolean,
  cross-phase proof, or sole availability is consent, and no browser URL exists
  after only stage one;
- code exchange admits only an effective canonical subset of the presenter-
  approved request, uses that subset as the exact granted set, and is never
  retried; refresh publishes in the same generation only for exact effective-
  scope equality plus unchanged connection/profile/registration-selection and
  record/adapter/protected-resource metadata/complete candidate set/
  authorization-server metadata/issuer-selection/network/resource-indicator/
  resource-endpoint/resource/issuer/principal bindings;
  known supersets and refresh-time reductions are completely quarantined as
  action required with no binding or maintenance authority, except that a
  replacement begun from `outcome_unknown` preserves that state and every
  predecessor/new quarantine,
  while invalid/ambiguous evidence or quarantine uncertainty becomes
  authorization `outcome_unknown` with no replay;
- every publishable credential candidate has a preexisting metadata-only
  `connection.authorization.oauth.credential_candidate.validation.v1` fact
  committing all original bindings, scope/grant, lease/fence/dispatch, and
  final-currentness evidence; recovery cannot synthesize it or publish a
  candidate after any committed precondition drifts;
- every credential revision is one complete immutable bundle containing the
  exact resource-indicator digest, and the durable private per-authorization
  custody inventory tracks every generation from pending/reserved through
  proven deletion; disconnect and connection deletion claim removal only after
  exact proof for every non-deleted entry;
- every OAuth-backed protected-resource token release uses the exact typed or
  MCP context membrane and a one-use access-token-release seal, with no refresh
  credential or vault exposure; the typed context is downstream of and seals
  exact connection/authorization binding plus resource-indicator/resource-
  endpoint-binding digests; invalidation makes no false claim to revoke a
  copied bearer value; the typed path additionally permits one request only,
  consumes its target/request-bound dispatch marker before token release, and
  uses the Core-approved address binding with TLS hostname verification, no
  proxy/DNS fallback/redirect/Bearer forwarding, and conservative post-marker
  uncertainty; after the one response returns, its exact one-use
  `admit_protected_response(bounded_response_bytes)` method is the only path to
  an opaque raw-response handle; only Core's later normalized-response scan
  while the use fence remains held joins that handle into the host-only final
  response-admission digest and permits provider response release;
- the OAuth endpoint projection must equal the sealed remote/typed endpoint and
  its downstream resource-endpoint binding enforces exact HTTPS origin plus
  path equality/segment-descendance; authorization, profile, scopes, token-
  release, and dispatch commitments all bind and revalidate that digest so a
  token for one resource cannot reach another endpoint;
- the host registration catalog is populated only by validated connection-
  plugin `connection.authorization.oauth.client_registration_declaration.v1`
  records or the controlling-terminal operator ceremony, and persists only as
  event-backed registration branes with local-operator-only source relations
  and origin-exact provenance; each record commits the stable plugin/local slot,
  one superseding `published` event changes currentness atomically within that
  slot using an exact null-or-current predecessor id+digest, different slots
  remain independently current, and `.retired` targets only the exact current
  record in one slot. HTTP and Shell remain inspection-only and dynamic
  registration is absent;
- one durable credential-mutation lease fences authorize, reauthorize, refresh,
  reconcile, and disconnect; the exact four-branch local reconciliation never
  repeats an external exchange;
- a pending discovery or browser ceremony can be cancelled or freshly restarted only while
  Core proves the code-exchange marker unconsumed; every restart is a wholly
  fresh two-stage flow with new approval records, phase proofs, metadata/
  candidate/issuer evidence, terms, state, PKCE and URL, while post-dispatch requests refuse and reconcile
  without replay across HTTP, CLI, and Shell; authorization launch has no opener
  or referrer and the callback replaces its query-bearing history entry with a
  fixed local completion path where supported;
- rotating-refresh CAS loss quarantines prior and candidate bundles; disconnect
  waits/fences and claims only proven local removal; local disconnect is not
  provider revocation; and reauthorization requires explicit profile rebind/
  regrant with no hidden retry or same-Run resume;
- explicit reauthorization transitions `ready -> authorizing` only under the
  credential-mutation lease, fences new protected-resource use, and retains the
  old binding/credential as an unusable predecessor; only a proven pre-exchange
  no-effect cancel/failure plus exact predecessor/currentness revalidation may
  restore `ready`;
- protected-resource 401/403 never triggers reactive refresh, runtime scope
  step-up, or replay in v1;
- new profiles are selectable immediately in the prompt panel after creation;
- active tabs spin, pending approvals and terminal limitations/uncertainty are
  distinct, known receipts and unknown inspection are accessible and honest,
  and no unresolved attempt is manufactured as a terminal receipt;
- per-operation approval uses one bounded, revisioned host long-poll attached
  by the foreground CLI and Shell, survives ordinary reconnect, and adds no
  unknown `agent.activity.v1` kind;
- v1 exposes honest local readiness and explicit Discover rather than an
  unimplemented connection-test control, and the new preset family remains
  opt-in without changing ADR-146's legacy global default while old-Shell
  compatibility is promised;
- HTTP uses separate new preset/inspection routes, CLI keeps safe activity on
  stderr and final output on stdout, and all three surfaces project the same
  sanitized durable facts; and
- exact commands run, results, remaining uncertainty, and all unrun gates are
  reported before handoff.
