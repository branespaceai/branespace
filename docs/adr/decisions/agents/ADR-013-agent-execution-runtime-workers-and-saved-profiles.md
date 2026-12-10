# ADR-013: Agent Execution Runtime, Worker Custody, and Unified Saved Profiles

Date: 2026-12-09

## Status

Accepted

Consolidates the `agent.run` capability boundary, event-first `Job` / `Run` / `Move` state machines,
content-free Core durable custody, clean-exec per-Run child worker IPC and reaping, finite
`SequentialRunDelegation` and two-phase `T0`/`T1`/`T2` computer custody, cancellation versus
`outcome_unknown` settlement, durable conversation workspace `inputs/`, `work/`, and `outputs/`
custody, and non-authorizing `Basic Inference` and `Agent` Saved Profiles. Cross-references refer
to the consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Goal-directed agent execution coordinates multi-step model reasoning (`ADR-009`), Memory recall and
observation (`ADR-011`), supervised computer execution (`ADR-015`), callable tools (`ADR-014`), and
durable conversation artifact publication (`ADR-007`, `ADR-010`). Running dynamic plugin loops
inside the parent Core process would make runaway handlers unkillable, while putting prompting,
decomposition, or critique heuristics in the kernel would freeze one agent architecture into Core.
Users also need durable named Profiles selecting agent, model, Memory, compaction, computer, and
tool compositions without turning configuration records into ambient execution permissions.

## Decision

### 1. `agent.run` Capability Separation, Non-Recursion, and Content-Free Core Custody

Inert steward `ai.branespace.core.agent_runtime` (`entrypoints: {}`) owns `HIGH`-risk `agent.run`
(`ADR-002`, `ADR-004`); sequential profiles binding `computer.execute` inherit `CRITICAL` approval
ceremony requirements from `computer.execute` (`ADR-015`). Unlike stateless single-call
`model.infer` (`ADR-009`), `agent.run` governs bounded execution over durable `Job`, `Run`, and
`Move` lifecycles (`AgentRunRequest` `"goal"` carries current-turn user text only, never ambiently
concatenated prior history; `ADR-010`).

- **Plugin strategy vs. Core custody:** Core owns zero prompting, goal decomposition, critique,
  replanning, or private model-output grammar parsing; concrete strategies reside in external
  agent-engine plugins. Neither worker callbacks nor tool brokers expose `agent.run` or generic
  capability invocation (**no recursive `agent.run`**).
- **Content-free Core durable custody:** Core tables, events, relations, traces, challenges, and
  `command_idempotency` rows store **zero** raw prompts, model outputs, recalled Memory text or
  vectors, raw computer `argv`/`cwd`/`stdout`/`stderr`, challenge secrets, or presenter keys.
  Computer callback outputs obey `computer.output_to_agent_bound_model_and_local_operator.v1`, and
  user-visible messages or generated files persist exclusively when committed through `ADR-007` and
  `ADR-010` transactions (respecting sticky `ADR-010` live app-data history consent when present).

### 2. Canonical `Job` / `Run` / `Move` State Machines and Model-Round Policy

Canonical truth resides in append-only `events` (`kernel.job.*`, `kernel.run.*`, `kernel.move.*`,
`kernel.agent.*`, and Saved Profile `kernel.agent_run.*`), `branes`, and `relations`
(`core.move.attempted_model_inference`, `core.move.attempted_computer_execution`,
`agent.run.computer_artifact_acquisition.v1`, and `core.conversation.turn.acquired_artifact_version`),
projected into `jobs`, `runs`, `moves`, `agent_run_sequential_move_prefixes`,
`agent_job_invocations`, and `agent_relation_targets` (`ADR-001`):

- **`JobState` and `RunState`:** `queued | running | completed | failed | cancelled`, admitting
  `queued -> {running, cancelled}` and `running -> {completed, failed, cancelled}`. Sequential Runs
  are non-resumable across process restarts; startup revokes stale-generation delegations and leaves
  unresolved in-flight executions nonterminal (`outcome_unknown`).
- **`MoveState` and contiguous sequential prefixes:** `pending | running | completed | failed |
  skipped` (`pending -> {running, skipped}`, `running -> {completed, failed}`). Sequential Runs
  create zero initial Moves (zero-Move completion is valid) and append Moves just in time (`recall`,
  `model_inference`, `computer_execute`, or `ADR-014` tool roles); database triggers on
  `agent_run_sequential_move_prefixes` forbid `skipped`, enforce `sequence = move_count + 1`, and
  require prior `last_move_state = "completed"` (at most one active tail Move per Run).
- **Move ceilings vs. function-tool model-round policy:** Generic and workspace sequential profiles
  impose no Core Move ceiling (engine plugins own private step/time preferences). Function-tool
  profiles (`ADR-014`) enforce capability policy `(scope_type = "capability_policy", scope_id =
  "agent.run", key = "execution.v1")` (`agent.run.policy.execution.v1`, default and historical
  `maximum_model_rounds = 33`, rejecting out-of-policy submissions without silent clamping),
  captured in `Job.created` metadata and enforced at every model Move admission as `min(captured,
  current)` (tightening permitted, widening forbidden) alongside `<= 32` bound tool definitions and
  `<= 32` tool invocations per Run.

### 3. Clean-Exec Per-Run Child Worker Custody and Honest `0.1.0` Trust Boundary

Dynamic sequential agent handlers are **never** imported into the parent Core process. Each
sequential Run spawns one dedicated child Python process (`sys.executable -I -B -m
branespace.app.runtime.agent_worker.process`) with a scrubbed environment, dedicated process
group/session (`start_new_session = true` on POSIX; job/process wrapper on Windows), and private
`socketpair` control plus parent-liveness descriptors:

- **IPC framing (`branespace.private.agent_run_sequential_worker.v1`):** Length-prefixed 4-byte
  big-endian `branespace.canonical_json.v1` frames enforcing **`65,536` bytes (`64 KiB`)** on
  bootstrap frames and **`4,194,304` bytes (`4 MiB`)** on semantic/callback frames, with strictly
  one callback in flight; malformed, duplicate, or trailing frames or premature exit poison the
  channel immediately.
- **Reaping and honest containment:** Termination performs graceful close followed by `SIGTERM ->
  SIGKILL` escalation and verified `wait()` reaping bound to `(run_id, session_id,
  worker_generation_id)`. In `0.1.0`, `plugin_code_containment = "none"`: the child worker runs as
  the same local OS user for fault, memory, and cancellation isolation, and claims **zero** security
  sandboxing against hostile installed plugin Python code (`ADR-006`).

### 4. Finite `SequentialRunDelegation`, 3-Way Denial Semantics, Cancellation, and Workspaces

- **Two-phase computer delegation (`T0 -> T1 -> T2`):** Initial supervised challenges
  (`agent_run_sequential_supervised_challenges`, `prepared | approved | consumed | expired |
  invalidated`, fixed `300s` TTL, sharing the `256`-active-challenge database cap and max `1` active
  per `(authority_scope, physical_resource_lock_id)`, pinned to the exact Web presenter session with
  zero raw Boolean consent or singleton inference) mint `agent_run_sequential_delegations` (`active |
  exhausted | expired | revoked | closed | quarantined`, positive `computer_allowance` and lifetime
  governed by `computer.execute.policy.run_delegated.v1`, `1..16` predicates; an already accepted
  trusted Shell Send may auto-consume the outer challenge **only** when every predicate requires
  `per_operation`, granting zero effect authority). Per-operation approvals
  (`agent_run_sequential_computer_operation_approvals`, `<= 300s` TTL, max `1` active per Run; plus
  optional request-scoped Web Shell exact-command or `O_DIRECTORY | O_NOFOLLOW` read-only folder
  repeat consent bound to the live Run and presenter) linearize in three steps (`ADR-015`): `T0`
  validates predicate and approval without reservation; `T1` atomically consumes approval,
  increments `allowance_reserved` (`<= allowance_total`, never refunded), records `intent_recorded`
  (`agent_run_sequential_computer_operations`), and starts the Move; `T2` commits
  `terminal_recorded`. Any post-`T1` fault or commit ambiguity activates physical resource
  quarantine, transitions delegation to `quarantined` (`computer_outcome_unknown`), and leaves the
  Run nonterminal (`running`, inspected as `outcome_unknown`) with zero automatic retry.
- **Three distinct denial behaviors:** (1) Denying a per-operation `computer.execute` approval is
  **Run-fatal across all profiles** (`computer_operation_approval_denied`, poisoning the worker
  channel). (2) Denying an `ADR-014` `tool_use` prompt (`agent_tool_operation_approvals` state
  `denied`) is **non-fatal**, disabling only that denied tool binding for the remainder of the Run
  (`approval_denied`) so the model can replan. (3) Refusing `computer.artifact.acquire` is
  **non-fatal**, returning `{"state": "unavailable"}` **without disabling the callback** (up to `64`
  attempts remain admitted unless turn cancellation was requested).
- **Cancellation and post-terminal Memory:** Cancellation CAS-transitions delegation to `revoked`,
  freezes callback delivery, and signals/reaps the worker before terminalizing. `Run` and `Job`
  settle to terminal `cancelled`, `failed`, or `completed` **if and only if** every admitted effect
  outcome is known and worker termination is proven; otherwise `Run` and `Job` remain nonterminal
  (`running` / `outcome_unknown`). In `memory_mode = "bound"`, Recall runs at most once over the
  initial goal, and post-terminal Observe runs at most once on known terminal outcomes (`completed |
  failed | cancelled`), never on `outcome_unknown` (`ADR-011`).
- **Operation-local workspace `inputs/`, `work/`, and `outputs/` custody (`ADR-007` parity):**
  Conversation tool Runs prepare `<app_home>/agent-session-workspaces/<turn_id>` (`0o700`, with
  `inputs/` copies of accepted attachments, `work/`, and empty `outputs/`, plus
  `branespace.operation_workspace.v1` guidance; excluded from backups and retained on disk without
  automatic post-Run deletion). On `completed` Run closure only, Core collects `outputs/` via
  `O_DIRECTORY | O_NOFOLLOW`, enforcing **`<= 4` single-link (`st_nlink == 1`) regular NFC-named
  files, `0..786,432` bytes (`768 KiB`) per file (`0`-byte empty files allowed), and `<= 2,097,152`
  bytes (`2 MiB`) aggregate** (sharing the `<= 16 MiB` aggregate / `<= 8 MiB` per-item turn
  publication
  ceiling when combined with native `image.generate.v2`; rejecting symlinks, hardlinks,
  subdirectories, and special files) and atomically publishes output artifacts, assistant message,
  and turn completion (`ADR-007`, `ADR-010`; zero partial outputs publish on failure, cancellation,
  or `outcome_unknown`).

### 5. Unified Non-Authorizing Saved Profiles, Digest Split, and `0.1.0` Cloud Seams

- **Saved Profile families (`0003_agent_configuration` + `0013_context_compaction`):** Saved
  Profiles are event-backed, CAS-revisioned (`expected_revision`), soft-deleted (`active |
  deleted`), **non-authorizing** presets (`^preset_[0-9a-f]{32}$`, with deterministic `preset_id`
  derivation proving onboarding-managed default lineage; `ADR-015`, `ADR-018`) carrying nullable
  correlated `(compaction_provider_id, compaction_provider_plugin_id)` (`ADR-010`):
  1. **`Basic Inference` (`agent.run.composition_preset.model_only.v1`):** Stored in
     `agent_run_model_only_composition_presets` and `agent_run_model_only_composition_preset_default`
     (`source = "kernel.agent_run.composition_presets"`).
  2. **`Agent` (`agent_run_sequential_composition_presets` + `..._default` +
     `agent_run_function_tool_preset_bindings`, `source =
     "kernel.agent_run.sequential_composition_presets"`):** Shares one table and active default
     pointer across read-only historical `sequential_trusted_host.v1..v3`, reserved legacy `v4`
     (auto-upgraded on startup when idle and lineage-proven; `ADR-015`), live workspace
     `sequential_trusted_host.v5` (mapping dynamically to `conversation_tools_trusted_host.v4` or
     `conversation_contextual_tools_trusted_host.v5`), and live function-tool
     `sequential_function_tools_trusted_host.v1` (`0..32` tool bindings, including unified
     `conversation_contextual_function_tools_trusted_host.v4`; `ADR-014`). Agent Profiles pin
     restart-stable `computer_selection_id` (`sha256:<64hex>` under
     `computer.resource.selection_id.v1`; `ADR-015`), and any mutating save or startup `v4 -> v5`
     upgrade checks `captured_sequential_profile_revisions` / nonterminal `conversation_agent_turns`
     in the **same** transaction so in-flight turns stay pinned to their exact historical snapshot.
- **Digest canonicalizers and `0.1.0` multi-tenant vs. cloud-offload seams:** Sequential bindings,
  delegations, plan HMACs, worker IPC frames, `computer_selection_id`, and function-tool disclosure
  bindings use `branespace.canonical_json.v1` (`ADR-002`), whereas single-move bindings,
  `scoped_permission_grants`, and `command_idempotency` digests use `scoped_authority_scope_digest` /
  sorted ASCII `json.dumps` (`ADR-004`). In `0.1.0`, Saved Profile tables and grants are
  instance-global (no `PrincipalScope` columns); `managed.http` executes only single-move
  `model_only.v1` and `contextual.v1` turns (`ADR-010`, `ADR-016`), while sequential child workers
  are personal-node only (`local.cli`, `local.http`, paired `remote.channel`). Provider-neutral
  `computer_selection_id` hashes (`sha256:<64hex>`) and host-mediated IPC computer/artifact
  callbacks preserve clean seams for future remote sandboxed computer providers (such as E2B or
  Modal; `ADR-015`) and tenant-scoped cloud worker pools without altering `Job`/`Run`/`Move` or
  Profile schemas.

## Consequences

Dynamic multi-step agent loops run in killable child processes with exact `T0`/`T1`/`T2` effect
linearization, honest non-containment disclosure, `ADR-007`-aligned workspace output publication,
and restart-stable non-authorizing Saved Profiles, retiring `4,488` lines of companion DTO dumps.
