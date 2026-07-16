# Test-Only Dynamic Agent Callback Proof Implementation Plan

Date: 2026-07-16

Status: Approved and in progress; test-only implementation evidence, not production authority

Purpose: Define the TDD sequence for a test-only proof of repeated
host-mediated model callbacks and contiguous durable Moves.

Authority: Non-authoritative supporting plan. It creates no contract, profile,
identity, production authority, or amendment to ADR-116.

Governing ADRs: ADR-002, ADR-004, ADR-010, ADR-016, ADR-023, ADR-028,
ADR-034, ADR-071, ADR-079, ADR-097, ADR-115, ADR-116, ADR-117, ADR-118.

## Goal

Prove, without exposing a production path, that an explicitly test-composed
agent handler can call the existing narrow host method
`context.invoke_bound_model_inference(payload)` repeatedly and that Core can
mediate each accepted callback as one durable, exactly sequenced Move with
strict authority, child-model facts, provenance, terminalization, revocation,
and fresh-process inspection.

The proof must leave all continuation and resource-policy choices with the
agentic-engine fixture. Core observes and validates the resulting Move
sequence; it does not choose its length or interpret the length as cost.

## Architecture

The experiment lives only in package-excluded test sources. A test-owned host
harness composes existing generic Core services and a deterministic agent
callable. The agent sees only a narrow, operation-scoped callback context. Each
callback causes the host harness to revalidate the sealed binding and grants,
allocate and start the next Move, invoke the exact bound leaf-model provider,
prove the child facts, create per-Move provenance, and complete the Move before
returning a sanitized child result.

The harness initializes Job and Run without a Move. When the agent returns or
raises, it freezes and revokes the callback context and closes Run and Job over
the durable Move prefix. Zero Moves, one Move, and many Moves are all
structurally possible; the agent fixture decides whether another callback is
useful.

No production `branespace` module implements this orchestration. If the proof
cannot be completed entirely through test composition over existing Core
primitives, stop and return to architecture review.

## Tech Stack

- Python 3.14
- `unittest`
- existing SQLite event, runtime, relation, transaction, scoped-permission,
  plugin-runtime, capability-contract, and strict model-child services
- deterministic fixture plugins and injected fault points
- Ruff

## Exact Baselines

At plan creation:

```text
Core repository       a8482c2a04a18d5289a10da5d8a642269eed5b37
Agentic repository    a7572c9a88b7b2d539cffea26ed0d439d24efebe
Agentic Core pin      a8482c2a04a18d5289a10da5d8a642269eed5b37
```

For this plan:

```text
$AGENTIC_REPO=/Users/ivansivak/dev/projects/branespace_plugins/agentic_engine
```

Implementation starts only from clean repositories. Re-verify all three exact
values before Task 0. If either repository has advanced, review the diff and
update this evidence rather than treating the recorded values as authority.

## Authority And Admission Boundary

ADR-116 currently assigns `budgets` to Core in its permanent ownership
paragraph and again describes a future profile as operating within host-owned
budgets. The reviewed direction is narrower and different:

```text
Core owns:
  mediation, exact binding, authority enforcement, durable lifecycle,
  Move sequencing, provenance, revocation, and strict inspection

Agentic-engine plugin owns:
  continuation, Move-limit policy, token/cost accounting, time policy,
  termination, planning, and all related parameters and defaults
```

A supporting plan cannot amend an Accepted ADR. Therefore:

1. this experiment remains budget-neutral and test-only;
2. it adds no Core `max_moves`, token/cost budget, agent timeout, deadline,
   remaining-budget state, budget failure code, or budget metadata;
3. the test-only external agent fixture may privately use
   `max_moves: int | None = None` as its own implementation policy; and
4. before any proof implementation, ADR-116 must receive one dated, narrow
   in-place amendment assigning agentic resource policy to the engine plugin.

Do not allocate ADR-120 merely for that correction. Production promotion may
still expose other durable choices that independently pass the ADR admission
gate, but this proof reserves none of them.

Two feasibility notes are non-authoritative and predate the reviewed ownership
correction:

```text
docs/superpowers/specs/2026-07-11-dynamic-agent-run-session-feasibility.md
$AGENTIC_REPO/docs/superpowers/specs/2026-07-12-dynamic-model-only-agent-run-feasibility.md
```

Their proposed Core-owned budgets, `max_model_moves`, eight-Move ceiling,
Core-mediated timeout, budget-bearing binding/grant/metadata fields, and Core
budget-exhaustion semantics are explicitly unadopted by this plan. Preserve
the records as historical evidence; add narrow precedence annotations rather
than rewriting their earlier analysis.

## Scope

### Implement In The Core Proof

- a test-only, multi-use, thread-affine callback controller;
- explicit test composition of one agent callable and one exact bound model
  provider;
- a sealed, test-owned operation snapshot containing only exact identity,
  contract, binding, and authority evidence;
- initialization of one running Job and one running Run with no Move;
- just-in-time allocation of one next-sequence Move per accepted callback;
- one strict model child and one exact per-Move provenance relation;
- atomic relation creation and Move completion before callback success returns;
- independent Run/Job completion after context freeze and final validation;
- canonical known-failure closure over a completed prefix and at most one
  active Move;
- retained-context denial, cross-thread denial, non-reentrancy, and fatal-state
  poisoning;
- fixed-size paged, fresh-process validation without a total Move ceiling;
- recursive metadata/content-policy inspection; and
- an external, test-only Agentic Engine fixture after the Core proof passes.

### Do Not Implement

- any production dynamic `agent.run` profile, schema, package, sidecar, runtime
  requirement, provider registration, command, grant command, CLI, HTTP route,
  shell surface, setting, feature flag, or response type;
- any change to `agent.run.single_move.model_only.v1`;
- any Core Move-count, token, monetary, latency, deadline, timeout, or
  termination policy;
- any Move-count ceiling, including a hidden test assumption of eight;
- any generic capability invoker, registry handle, service locator, callback
  bus, plugin-visible transaction, or Job/Run/Move mutation API;
- any migration, new table, background worker, lease, checkpoint, recovery,
  replay, artifact, memory, tool, computer-resource, or nested-agent behavior;
- any hard-termination claim for same-process plugin code; or
- any production change in the external Agentic Engine manifest or runtime.

## Expected File Map During Execution

Core governance reconciliation before proof implementation:

```text
Modify: docs/adr/ADR-116-distinct-bounded-agent-run-capability-and-durable-single-move-boundary.md
Modify: docs/superpowers/specs/2026-07-11-dynamic-agent-run-session-feasibility.md
```

Core proof:

```text
Create: tests/dynamic_agent_callback_proof.py
Create: tests/dynamic_agent_callback_restart_probe.py
Create: tests/test_dynamic_agent_callback_proof.py
Modify: tests/test_agent_run_contracts.py
Modify: tests/test_agent_run_generic_exclusions.py
```

External Agentic Engine proof, only after a clean committed Core proof:

```text
Create: tests/dynamic_agent_callback_fixture.py
Create: tests/test_dynamic_agent_callback_external_proof.py
Modify: acceptance/adr116-core-baseline.json
Modify: docs/superpowers/specs/2026-07-12-dynamic-model-only-agent-run-feasibility.md
```

Production source that must remain unchanged throughout this plan:

```text
branespace/**
plugins/**
shell/**
pyproject.toml

$AGENTIC_REPO/plugin.json
$AGENTIC_REPO/agentic_engine_runtime/**
$AGENTIC_REPO/agentic_engine_plugin/**
```

`pyproject.toml` currently packages only `branespace*`; this is part of the
unreachability proof. Do not change package discovery to accommodate test
support.

## Invariants

Every task must preserve all of the following:

```text
the only production agent-run profile is agent.run.single_move.model_only.v1
v1 remains one callback, one pre-created Move, and one child model attempt
the dynamic experiment is unreachable through normal runtime registration
the dynamic experiment has no accepted or reserved public identity
test facts never reuse accepted ADR-116 Job, Move, intent, failure, or trace schemas
the plugin receives no provider id, route, durable id, registry, or mutator
the selected leaf provider and model are exact and cannot fall back
the selected model contract intersection comes from one sealed generation
every callback revalidates exact binding and both relevant authorities
each admitted callback alone allocates exactly one next-sequence Move
provider code executes outside database transactions
successful callback return follows durable Move provenance and completion
known failure never reinvokes either provider
outcome_unknown never triggers guessed compensation
completed-prefix Moves remain completed after a later failure
Core never compares Move count to a policy maximum
Core stores no agentic budget, cost, token, timeout, or termination policy
all goals, prompts, responses, control text, secrets, and raw errors are transient
```

Here, production-unreachable means absent from the installed runtime package,
production imports/exports, registration, manifests, and callable surfaces.
It is not a sandbox claim: a trusted same-user plugin in a source checkout can
read local source files. If the proof requires literal filesystem secrecy from
same-process plugins, stop; that requires a separately accepted isolation
boundary, not Python naming conventions.

## Task 0: Reconcile The Governing Ownership Sentence

This task is a production-promotion prerequisite and must be completed before
proof code is written, because implementation work must not rely on a
conversation to override an Accepted ADR.

**Files:**

- Modify:
  `docs/adr/ADR-116-distinct-bounded-agent-run-capability-and-durable-single-move-boundary.md`
- Modify:
  `docs/superpowers/specs/2026-07-11-dynamic-agent-run-session-feasibility.md`
- Test: `tests/test_project_metadata.py`

- [ ] **Step 1: Record a dated in-place amendment in ADR-116 Status**

State narrowly that agentic resource policy belongs to the engine plugin. The
amendment must not alter the accepted single-Move v1 proof, its fixed
cardinality, authority, lifecycle, schemas, or production eligibility.

- [ ] **Step 2: Correct the two ownership paragraphs**

Remove `budgets` from the list of permanent kernel responsibilities. Add
Move-limit policy, token/cost accounting, time policy, and termination policy
to the agentic-engine side. Replace the future `host-owned ... budgets`
wording with host-mediated authority and role binding plus engine-owned
resource policy.

Do not weaken Core-owned capability policy, scoped-grant enforcement,
revocation, or generic platform resource safeguards. The amendment concerns
agentic semantic/resource policy, not the kernel's right to reject unauthorized
host work.

- [ ] **Step 3: Verify the ADR corpus remains structurally valid**

Add a dated note near the Core feasibility record's status explaining that its
Core-owned budget sections are historical, unadopted input and that the amended
ADR-116 ownership rule governs. Do not rewrite its original analysis or turn
the feasibility record into an authority source.

Then verify the ADR corpus remains structurally valid.

Run:

```bash
.venv/bin/python -m unittest tests.test_project_metadata -v
git diff --check
```

Expected: PASS. No new ADR file, Proposed-register entry, companion, or decision
spine change.

- [ ] **Step 4: Stop for review if the amendment requires broader semantics**

If review concludes the correction changes more than the two bounded ownership
sentences, stop. Apply the ADR admission gate before broadening this task.

## Task 1: Freeze V1 And Prove Production Unreachability

**Files:**

- Modify: `tests/test_agent_run_contracts.py`
- Modify: `tests/test_agent_run_generic_exclusions.py`
- Test: existing v1 agent-run suites

- [ ] **Step 1: Add explicit v1 closed-schema regression cases**

Add cases proving current v1 request, provider-result, binding, authority,
Job-metadata, Move-metadata, failure-closure, and response validators reject
agent-policy fields such as:

```text
max_moves
move_limit
token_budget
cost_budget
time_budget_ms
timeout_ms
deadline
remaining_budget
```

Keep `generation.max_output_tokens` valid only inside transient
`model.infer.v1` request data. It is a per-inference generation parameter, not
an `agent.run` budget.

- [ ] **Step 2: Add normal-registration exclusion tests**

Prove that:

- the runtime loader accepts only the existing v1 agent requirement;
- no dynamic profile or requirement is registered;
- no production manifest, sidecar, command, CLI, HTTP route, or exported
  `branespace` symbol exposes the proof;
- `pyproject.toml` still packages only `branespace*`; and
- an installed Core wheel contains no `tests` package or proof module.

An sdist or editable source checkout may contain test sources; that does not
make them a production runtime surface. Do not claim filesystem containment
against same-user code.

- [ ] **Step 3: Run the new characterization tests**

Run the exact new methods first with `-v`. Expected: PASS immediately because
they characterize already-correct production behavior. Reserve RED/GREEN
expectations for the new test-only proof implementation.

- [ ] **Step 4: Keep the characterization Core-local**

Do not add a dynamic identity or implementation to make the tests pass. The
green result comes from proving the current production surface is unchanged.
Do not read or require the sibling Agentic checkout from Core tests; external
production-file assertions belong only in Task 7.

- [ ] **Step 5: Run the complete v1 regression slice**

```bash
.venv/bin/python -m unittest -v \
  tests.test_agent_run_contracts \
  tests.test_agent_run_provider_context \
  tests.test_agent_run_lifecycle \
  tests.test_agent_run_terminalization \
  tests.test_agent_run_facts \
  tests.test_agent_run_inspection \
  tests.test_agent_run_invocation \
  tests.test_agent_run_generic_exclusions \
  tests.test_cli_agent_runs \
  tests.test_http_agent_runs
```

Expected: PASS with the exact current golden digests and single-Move behavior.

## Task 2: Build The Test-Only Multi-Use Callback Controller

**Files:**

- Create: `tests/dynamic_agent_callback_proof.py`
- Create: `tests/test_dynamic_agent_callback_proof.py`

- [ ] **Step 1: Write failing sequential-callback tests**

In `DynamicAgentCallbackControllerTests`, cover:

- zero callbacks followed by freeze;
- one and two sequential owner-thread callbacks;
- 1,000 cheap sequential callbacks with no cardinality failure; and
- stable callback ordinal values beginning at one.

The controller constructor accepts only a host callback. Its signature and
state must not contain `max_moves`, tokens, cost, time budget, timeout,
deadline, or remaining-budget concepts.

- [ ] **Step 2: Write failing lifetime and abuse tests**

Cover:

- a cross-thread attempt poisons and revokes the context;
- reentrant use poisons and revokes the context;
- an invalid host result poisons and revokes the context;
- a fatal child result prevents all later callbacks;
- freeze is idempotent and captures the exact attempted/completed count; and
- a retained handle after freeze performs no host work.

- [ ] **Step 3: Run the focused tests and verify RED**

```bash
.venv/bin/python -m unittest -v \
  tests.test_dynamic_agent_callback_proof.DynamicAgentCallbackControllerTests
```

Expected: FAIL because the test-only controller does not exist.

- [ ] **Step 4: Implement the smallest test-only controller**

Implement it only in `tests/dynamic_agent_callback_proof.py`. Reuse the v1
context's thread-affinity and freeze/revoke lessons, but do not import or modify
`BoundModelAttemptController`, change its cardinality, or make a shared
production abstraction.

The controller may count observed callbacks for internal integrity and
inspection. It must never compare the count with a policy maximum.

- [ ] **Step 5: Run the controller tests and verify GREEN**

Run the focused class, then `tests.test_agent_run_provider_context` to prove v1
remains independently one-shot.

## Task 3: Prepare A Sealed, Budget-Neutral Test Operation

**Files:**

- Modify: `tests/dynamic_agent_callback_proof.py`
- Modify: `tests/test_dynamic_agent_callback_proof.py`

- [ ] **Step 1: Write failing exact-selection and contract-intersection tests**

Use temporary source roots containing:

- one source-only test agent consumer that requires the exact
  `model.infer.v1` contract;
- two active terminal model providers so sole-candidate selection cannot pass;
- one exact selected model-provider sidecar; and
- explicit caller, agent, provider, and model identities supplied by test host
  composition.

The prepared proof snapshot must intersect, for the selected leaf provider:

```text
trusted exact steward package
agent consumer requirement
provider source compatibility reference
provider runtime sidecar
activated manifest and runtime artifact revision
explicit selected provider and model
```

Missing, duplicate, conflicting, stale, or mismatched evidence must deny before
Job creation. Unrelated invalid providers must not deny the selected valid
operation.

- [ ] **Step 2: Write failing authority tests**

Use the existing generic scoped-permission substrate through host-only test
composition:

- one test-scoped caller-to-operation grant commits to the exact prepared
  identity/binding digest without budget fields; and
- the agent consumer holds the ordinary exact `model.infer` provider/model
  grant.

Prove missing or revoked grants deny before lifecycle and that changing any
selected identity changes the proof binding. Do not create a production grant
command or reuse `agent.run.authority_scope.v1` for different semantics.

- [ ] **Step 3: Write failing sealed-generation tests**

After preparation, mutate source fixture paths and prove the mounted operation
uses only the sealed activation/runtime/catalog snapshot. A new preparation
must detect the changed or stale source through the ordinary lifecycle rules.

- [ ] **Step 4: Run the focused tests and verify RED**

Expected: FAIL because no test-owned prepared-operation builder exists.

- [ ] **Step 5: Implement the private prepared-operation value**

Keep the value in test support. It may carry exact ids, manifest digests,
runtime artifact revisions, contract package identity/digest, binding digest,
and authority-scope digests. It must not carry agentic policy.

The test-only scope marker is not an accepted contract identity. It may exist
only in temporary test homes and test code and must never appear in manifests,
contract catalogs, production exports, or repository-local durable data.

- [ ] **Step 6: Verify admission stays pre-lifecycle**

For every negative case, read the temporary database and assert no proof Job,
Run, Move, intent, relation, or trace exists.

## Task 4: Prove Just-In-Time Multi-Move Lifecycle And Provenance

**Files:**

- Modify: `tests/dynamic_agent_callback_proof.py`
- Modify: `tests/test_dynamic_agent_callback_proof.py`

- [ ] **Step 1: Write failing initialization tests**

Prove one transaction creates and starts exactly one Job and one Run and no
Move. Test Job metadata contains exact identity/binding/authority evidence and
no goal, result, policy, budget, cost, token, timeout, or deadline values.

Use fixture-local Job/Move types and metadata markers in temporary homes. Do
not call ADR-116's v1/v2 Job or Move payload builders or persist their schema
ids under different cardinality semantics.

- [ ] **Step 2: Write failing one-, two-, and seventeen-Move success tests**

Use scripted finite agent handlers. Seventeen is deliberate: it catches the
abandoned eight-Move assumption without making seventeen a new limit.

For each callback require this order:

1. validate controller state;
2. revalidate sealed binding and both grants;
3. create the next Move and transition it to `running` in one transaction;
4. prepare the exact bound model invocation;
5. append one fixture-local Move intent and revalidate immediately before the
   provider side effect;
6. execute a test-only strict child adapter outside database transactions;
7. validate its unique fixture intent plus genuine model-started,
   model-terminal, and capability-trace facts;
8. atomically create one fixture-local Move/model relation and transition only
   that Move to `completed`; and
9. read back the relation and Move before returning callback success.

Assert Move sequences are exactly `1..K`, where `K` is the number of callbacks
the fixture actually made. No route fallback or provider reinvocation is
permitted.

- [ ] **Step 3: Write a zero-Move success test**

A fixture that returns a valid final result without requesting model inference
may complete its Run and Job with no Moves. Core must not invent a minimum
Move count as agent semantics.

- [ ] **Step 4: Write per-Move authority and drift tests**

Cover revocation and binding/contract drift:

- before the first Move;
- between completed Moves;
- after Move allocation but before the model side effect; and
- after the final Move but before Run/Job finalization.

No denied stage may issue a later provider call. Earlier completed Moves remain
completed.

- [ ] **Step 5: Implement the minimal host orchestration in test support**

Compose `RuntimeService`, the SQLite stores/unit of work, strict child
execution primitives, relation validation, and current model-inference
preparation from the host side. Do not give any of those objects or imports to
fixture plugin code.

Do not call `execute_strict_model_child` unchanged: it appends ADR-116's
accepted intent event identity itself. Build a test-only adapter from its
lower-level model preparation, provider invocation, model started/terminal,
trace, and readback patterns, while using fixture-local intent and relation
identities. If this requires modifying shipped helpers or reusing accepted
ADR-116 payload semantics, stop for architecture review.

Do not refactor current production v1 modules merely to reduce duplication in
an experiment. Duplication in package-excluded test support is preferable to a
premature shared production abstraction.

- [ ] **Step 6: Run focused success and revocation tests**

Expected: PASS for zero, one, two, and seventeen Moves, with v1 regression
tests still passing.

## Task 5: Prove Finalization, Failure Closure, And Outcome Uncertainty

**Files:**

- Modify: `tests/dynamic_agent_callback_proof.py`
- Modify: `tests/test_dynamic_agent_callback_proof.py`

- [ ] **Step 1: Write failing successful-finalization tests**

After the handler returns:

- freeze and revoke the context;
- validate the complete contiguous Move sequence, regardless of count;
- validate one unique child chain and relation for every Move;
- validate final authority and sealed binding;
- append one fixture-local metadata-only outer completion fact; and
- transition Run and Job to `completed` in one transaction.

Do not use ADR-116's v1/v2 response, failure-closure, intent, Job/Move metadata,
or outer-trace payload shapes for the experiment. Every fixture-local marker
exists only in test code and temporary homes and creates no compatibility
identity.

The final result may report an observed completed-Move count for inspection,
but Core must not evaluate that count against a maximum.

- [ ] **Step 2: Write failing known-failure tests**

Cover:

- handler failure before any callback;
- malformed callback payload after Move allocation;
- model authority denial before provider execution;
- model provider failure and invalid response;
- malformed or duplicate child facts;
- relation write failure;
- Move transition failure;
- final outer-trace failure;
- Run transition failure;
- Job transition failure;
- reentrancy and cross-thread use while the operation is active; and
- final provider result invalidity.

Known failure preserves every completed Move, fails at most one active Move,
records one sanitized test-only closure, and fails Run and Job exactly once.
Neither provider is retried during closure.

A retained callback used after freeze/finalization is denial-only: it performs
no host work and must not retroactively change an already completed or failed
Run.

- [ ] **Step 3: Write failing transaction-uncertainty tests**

Inject commit-dispatch and readback uncertainty during:

- initialization;
- Move allocation;
- per-Move relation/completion;
- failure closure; and
- final success closure.

Return `outcome_unknown` without guessed compensation, replacement facts,
provider reinvocation, or structural corruption repair.

- [ ] **Step 4: Implement the smallest prefix-aware finalizers**

Keep finalizers test-only and separate from the current v1 function that
atomically closes its single Move, Run, and Job. Do not add policy semantics or
generalize into a production lifecycle framework.

- [ ] **Step 5: Run focused fault matrices**

Assert call counts, states, event/relation cardinalities, and sanitized fixed
reasons after every injected fault.

## Task 6: Prove Paged Fresh-Process Inspection And Content Exclusion

**Files:**

- Modify: `tests/dynamic_agent_callback_proof.py`
- Create: `tests/dynamic_agent_callback_restart_probe.py`
- Modify: `tests/test_dynamic_agent_callback_proof.py`

- [ ] **Step 1: Write failing restart-inspection tests**

Start a new Python process against each temporary database and inspect:

- successful zero-, one-, two-, and seventeen-Move runs;
- a failed run with zero Moves;
- a failed run with a completed prefix and one failed active Move; and
- an interrupted running prefix.

The subprocess must reconstruct state only from SQLite. It may not reuse the
in-memory controller, prepared operation, provider result, or fixture call
log.

- [ ] **Step 2: Write a fixed-page, no-total-limit Move reader**

The private test inspector reads Moves by `(run_id, sequence)` in a fixed page
size with a cursor using read-only SQL inside test support. The current
production Move read helpers do not expose a sequence cursor. The page size is
a memory/work bound, not a semantic Move limit. Continue until an empty page
and reject gaps, duplicates, reversed sequences, foreign Runs, or malformed
rows.

Do not use the old feasibility design's `eight plus one` sentinel and do not add
a production read API solely for this experiment.

- [ ] **Step 3: Validate child facts and relations incrementally**

For each Move, use fixed cardinality limits plus a sentinel to require exactly
one intent, model-started event, model-terminal event, capability trace, and
Move/model relation. In each isolated temporary home, page events by global
ledger sequence/type and resolve referenced events by exact id. Use bounded
per-Move relation reads. Do not invent an operation-scoped production API or
materialize the full ledger.

- [ ] **Step 4: Write recursive content and policy-leak tests**

Seed distinctive goal, prompt, model output, provider-error, connection, and
secret markers. Recursively inspect Jobs, Runs, Moves, events, relations,
traces, errors, and subprocess output. None may contain those markers.

Also assert proof durable facts contain no agentic policy keys or fixture
policy values. Scope this assertion to agent-run proof facts; do not globally
ban words such as `token`, `cost`, or `budget`, which are legitimate in other
contracts and settings.

- [ ] **Step 5: Run the restart and inspection suite**

Expected: PASS with bounded pages and no total semantic Move cap.

- [ ] **Step 6: Review, commit, and clean the Core proof**

Review the full Core diff, run Tasks 1-6 again, and commit the approved ADR
clarification, historical-precedence annotation, and test-only proof. Record
the exact commit and require:

```bash
git status --porcelain=v1 --untracked-files=all
```

Expected: no output. Do not begin the external phase from a dirty or uncommitted
Core checkout because the external verifier rejects it.

## Task 7: Add The External Test-Only Agentic Engine Fixture

Start only after Tasks 0-6 pass and the Core proof is committed on a clean
branch. The external verifier requires an exact clean Core pin.

**External repository files:**

- Create: `tests/dynamic_agent_callback_fixture.py`
- Create: `tests/test_dynamic_agent_callback_external_proof.py`
- Modify: `acceptance/adr116-core-baseline.json`
- Modify:
  `docs/superpowers/specs/2026-07-12-dynamic-model-only-agent-run-feasibility.md`

- [ ] **Step 1: Freeze production Agentic files**

Add source-hash assertions for `plugin.json`, `agentic_engine_runtime/`, and
`agentic_engine_plugin/`. Add narrow AST assertions proving the production
agent handler remains one-shot and has not gained a dynamic profile, second
production handler, Core import, lifecycle mutator, route input, provider
registry, Core-owned policy input, or feature flag. Do not reinterpret or
change an existing private engine configuration merely to reuse it in this
proof.

Add a dated status note to the external feasibility record stating that its
host Move/timeout budget proposal is historical and unadopted after the
ADR-116 ownership correction. Preserve the original feasibility analysis.

- [ ] **Step 2: Build a separate test-only engine fixture**

The fixture owns its continuation strategy and may define:

```python
max_moves: int | None = None
```

`None` means the engine applies no Move-count policy. The fixture keeps this
value in transient plugin state. It is absent from the host context, binding,
grants, durable Core facts, and public production files.

Do not add speculative token, monetary, or time policy fields merely because
they may be useful later. Add them only when the Agentic Engine has a concrete
implementation that consumes them.

- [ ] **Step 3: Write continuation tests driven by transient model output**

Use deterministic outputs to make the fixture finish after one, two, and
seventeen callbacks under the same Core binding. This proves the engine—not
Core—decides whether to continue and that eight is not a hidden ceiling.

- [ ] **Step 4: Write a plugin-local optional-limit test**

Configure `max_moves=2` and script a third continuation request. The engine
must stop before a third host callback. Core records no `budget_exhausted` or
`move_limit` concept and persists no policy value. Any resulting agent failure
is the sanitized consequence of plugin behavior, not a Core budget decision.

- [ ] **Step 5: Run the external forbidden-source audit**

The fixture must not import Core app/data-layer modules, retain its context,
receive provider ids or durable ids, discover registries, mutate lifecycle,
invoke a generic capability, or persist plugin policy through Core facts.

The external test harness must load the Core test-support module from the exact
pinned checkout with `importlib.util.spec_from_file_location` under a unique
module name. This avoids the two repositories' top-level `tests` package-name
collision. The fixture itself may use only the narrow provider context it is
passed and must not perform this loading.

- [ ] **Step 6: Repin only after the Core proof commit is final**

Update `acceptance/adr116-core-baseline.json` to the exact clean Core commit.
Do not weaken the exact-pin or clean-checkout assertions.

- [ ] **Step 7: Run the external verifier**

From the Agentic repository, using the Core Python environment:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python scripts/verify.py
```

Expected: all existing production tests plus the test-only dynamic proof pass
against the exact clean Core pin.

- [ ] **Step 8: Review and commit the external proof**

Review the external diff, commit only the test fixture, tests, exact Core pin,
and feasibility precedence note, rerun `scripts/verify.py`, and require a fully
clean external worktree. Production manifest and runtime hashes must still
match their pre-proof values.

## Task 8: Full Verification And Stop Gate

- [ ] **Step 1: Run focused Core proof and v1 regression suites**

```bash
.venv/bin/python -m unittest -v \
  tests.test_dynamic_agent_callback_proof \
  tests.test_agent_run_contracts \
  tests.test_agent_run_provider_context \
  tests.test_agent_run_lifecycle \
  tests.test_agent_run_terminalization \
  tests.test_agent_run_facts \
  tests.test_agent_run_inspection \
  tests.test_agent_run_invocation \
  tests.test_agent_run_generic_exclusions
```

- [ ] **Step 2: Run the full Core suite and Ruff**

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ruff check branespace tests
git diff --check
```

- [ ] **Step 3: Run complete forbidden-surface searches**

Confirm no production source contains a prospective dynamic profile or proof
marker and no proof module is part of the built package. Confirm both
production repositories remain free of direct cross-plugin imports and broad
provider-visible host powers.

- [ ] **Step 4: Record exact evidence**

Record clean commits, test counts, deliberate skips, source/runtime artifact
revisions used by fixtures, and sanitized outcomes. This evidence is not an
ADR and grants no production authority.

- [ ] **Step 5: Apply the deletion/promotion stop gate**

Delete the test-only implementation and fixtures if:

- repeated mediation requires a plugin-visible lifecycle mutator, registry,
  generic invoker, direct plugin import, or Core-owned continuation policy;
- exact authority, binding, selected-model contract intersection, per-Move
  provenance, prefix failure, or fresh-process inspection cannot fail closed;
- no external Agentic fixture passes solely through the narrow callback; or
- the experiment requires shipped dormant code to remain available.

If both Core and external proofs pass, stop. Passing permits a separate
production architecture review; it does not authorize registration, public
identity allocation, command exposure, or promotion.

## Self-Review Checklist

Before treating this plan as ready to execute, answer every item with evidence:

- [ ] Does every experimental implementation file live under `tests/`?
- [ ] Is ADR-116's budget ownership reconciled before proof code begins?
- [ ] Are the stale eight-Move and Core-deadline assumptions absent?
- [ ] Are all experiment Job, Move, intent, relation, failure, and completion
      markers fixture-local rather than reused ADR-116 v1/v2 schemas?
- [ ] Can zero, one, two, and seventeen Moves complete without Core policy?
- [ ] Does the engine-local `max_moves=None` remain invisible to Core?
- [ ] Are exact identity, contract, binding, and authority checks still
      repeated before every mediated callback and finalization?
- [ ] Does each successful callback return only after its Move is durably
      related and completed?
- [ ] Does known failure preserve a completed prefix without reinvocation?
- [ ] Does post-freeze retained-context use leave terminal state unchanged?
- [ ] Does `outcome_unknown` avoid guessed repair?
- [ ] Is inspection paged without a total Move limit?
- [ ] Can the Core proof run without the sibling Agentic checkout?
- [ ] Does the external harness load Core test support by exact pinned path
      without exposing that loader to the fixture?
- [ ] Are v1 identities, schemas, behavior, registrations, CLI, and HTTP
      byte-for-byte or behaviorally unchanged as applicable?
- [ ] Does the external fixture use only the narrow context and keep all
      continuation/resource policy private?
- [ ] Does passing end at an explicit production stop gate?
