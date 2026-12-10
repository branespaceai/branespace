# ADR-015: Supervised Computer Execution, Trusted-Host Authority, and Profile Selection

Date: 2026-12-09

## Status

Accepted

Consolidates `CRITICAL` `computer.execute` and linked `computer.artifact.acquire` contracts under
`ai.branespace.core.computer_resources`, `trusted_host` POSIX `posix_argv` and Windows
`CreateProcessW` wire and privilege rules, honest zero-sandbox `socketpair` worker supervision,
direct CLI TTY versus Run-delegated `T0`/`T1`/`T2` approval custody, derived post-`T1`
physical-resource quarantine, and restart-stable `computer_selection_id` Profile selection.
Cross-references refer to the consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Software engineering, file transformation, and local automation workflows require controlled process
execution and post-run regular-file snapshot acquisition on the operator's host (`ADR-013`,
`ADR-014`). Treating shell execution as an ordinary plugin tool or HTTP bearer action would bypass
physical/host safety boundaries, while claiming security sandboxing for unisolated `current_user`
child processes would misrepresent the trust model. In addition, durable Agent Saved Profiles must
reference a chosen computer target stably across process restarts without coupling stored Profiles
to ephemeral per-mount handles or blocking future isolated cloud sandboxes.

## Decision

### 1. Stewarded `CRITICAL` Contracts, OS Privilege Rejection, and Zero-Sandbox Supervision

Inert steward `ai.branespace.core.computer_resources` (`entrypoints: {}`) owns two
`RiskClass.CRITICAL` capabilities excluded from generic capability invocation (`ADR-002`,
`ADR-004`):

1. **`computer.execute`:** `computer.execute.trusted_host.posix_argv.v1` (macOS/Linux providers
   `ai.branespace.provider.computer.local_{macos,linux}`) and
   `computer.execute.trusted_host.windows_create_process.v1` (Windows provider
   `ai.branespace.provider.computer.local_windows`), sharing closed request/response schemas
   `computer.execute.request.trusted_host.v1` and `computer.execute.response.trusted_host.v1`.
2. **`computer.artifact.acquire`:** `computer.artifact.acquire.v1` (`path` `1..4,096` UTF-8 bytes,
   `<= 120s` deadline, raw contract `0..16,777,216` bytes [`16 MiB`] over single-link [`st_nlink ==
   1`] regular `S_ISREG` NFC files opened by the provider via `O_NOFOLLOW` with pre/post `fstat` and
   zero symlink traversal, returning `acquired | unavailable` across `8` closed `reason` codes, while
   Core's `RunArtifactCustody` rejects `0`-byte files [`unavailable`] in Run acquisition),
   explicitly linked (`declare_computer_artifact_acquisition`) to one `computer.execute` provider in
   the **same** plugin release (`ADR-007`, `ADR-013`, `ADR-014`).

Concrete providers register via `declare_computer_resource_resolver`
(`computer.resource.declaration.trusted_host.v1`: `target_kind = "local_current_host"`,
`trust_class = "trusted_host"`, `principal_class = "current_user"`, `containment = "none"`, sidecar
`plugin_code_containment = "none"`):

- **Fail-closed privilege and elevation rejection:** Pre-mount and pre-dispatch probes reject
  elevated or drifted host credentials: macOS rejects `uid == 0`, `real != effective` UID/GID, or
  `> 256` supplementary groups; Linux cross-checks `/proc/thread-self/status` and
  `/proc/thread-self/ns/user`, rejecting any `(real, effective, saved, filesystem)` UID/GID mismatch
  or **any non-zero Linux capability bit** (`CapInh`, `CapPrm`, `CapEff`, `CapAmb`); Windows
  requires an unelevated primary token (`TokenElevation == 0`, `TokenUIAccess == 0`, Medium
  integrity `S-1-16-8192`, zero thread impersonation, no `SYSTEM`/service/enabled `Administrators`
  SID, privileges strictly within the `5` ordinary user privileges, admitting only standard user
  tokens or interactive UAC-filtered split tokens where `S-1-5-32-544` is
  `SE_GROUP_USE_FOR_DENY_ONLY`).
- **Out-of-process worker supervision (zero sandbox claim):** `ComputerProviderSupervisorManager`
  spawns one clean-exec worker (`sys.executable -I -B -m branespace.app.runtime.computer.worker`)
  over **two `socketpair` channels** (`control` + `liveness`, with five canonical-JSON frame
  ceilings: `4,096` B control, `16,384` B handshake, `131,072` B execution request, `2,228,224` B
  execution response, and `22,400,000` B acquisition response; `5.0s` POSIX / `10.0s` Windows
  handshake deadline; `0.05s` worker parent-liveness poll with `31.0s` parent-loss exit; scrubbed
  environment; POSIX `start_new_session` + exact-PID `os.kill` `SIGTERM -> SIGKILL` and
  detached-`Popen` exact-PID `waitpid` custody treating `ECHILD` as `LOST` without ever synthesizing
  exit `0`; Windows `CreateProcessW` inside a dedicated Job object with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`), freezing the mounted worker generation in memory post-`T1`
  until definite settlement. Process separation, `cwd`, timeouts, and stream caps are **lifecycle
  hygiene only**, never a security sandbox against `current_user` commands or installed plugin code
  (`ADR-006`).

### 2. Closed Wire Bounds and Direct TTY vs. Run-Delegated Supervision

- **Request and response bounds:** Requests (`{schema_version: 1, executable, arguments, cwd}`)
  require absolute `executable` and `cwd` (`1..4,096` Unicode scalars and UTF-8 bytes, no `NUL` or
  lone surrogates) and `0..128` `arguments` (`0..8,192` scalars/UTF-8 bytes each, `<= 65,536`
  aggregate), with `stdin = EOF`, `deadline_milliseconds` `1..120,000`, `concurrency = 1`, and zero
  shell string, `shell = true`, `PATH` lookup, environment override, or retry. POSIX passes literal
  `(executable, *arguments)` to `execve`/`posix_spawn`; Windows passes `lpApplicationName =
  executable` to `CreateProcessW` (`ShellExecute` forbidden) with
  `computer.execute.windows_command_line.msvcrt.v1` (`<= 32,767` UTF-16LE code units including
  terminating `NUL`; Windows conversation shell runs require optional operator-selected
  `shell.windows.powershell.desktop.v1` via `GET/POST /api/v1/onboarding/windows-powershell`,
  pinning ordered `-NoLogo -NoProfile -NonInteractive -Command` arguments). Responses (`outcome` in
  `completed | launch_failed |
  cancelled | deadline_exceeded | output_limit_exceeded`) include or omit `stdout`, `stderr`
  (`0..786,432` bytes [`768 KiB`], `0..1,048,576` canonical base64 chars, `complete: bool`), and
  `termination` together (POSIX `exit_code` `0..255` or `signal` `1..127`; Windows `exit_code`
  `0..4,294,967,295`, `signal` forbidden).
- **Direct-supervised vs. Run-delegated authority and invalidation precedence:**
  1. **Direct (`computer.execute.direct_supervised.v1`, policy
     `computer.execute.policy.direct_supervised.v1`):** `300s` challenge
     (`computer.execute.supervised_challenge.v1`, `32`-byte unpersisted CSPRNG token keying
     `hmac-sha256:<64hex>` `plan_commitment` over `computer.execute.plan.direct_supervised.v1`
     `<= 65,536` bytes) approved **exclusively** on a local CLI controlling TTY (`/dev/tty` or
     `CONIN$`/`CONOUT$`, `allowed_origins = ("local.cli",)`, zero HTTP/Web/remote approval route,
     enforcing scalar ASCII-only escaping without Unicode normalization, rejecting lone surrogates,
     and verifying an empty input buffer [`FIONREAD` / Windows console buffer] before prompt read) by
     typing `execute <16-hex-fingerprint>` (`<= 80` bytes) to mint single-use
     `computer.execute.supervised_authority.v1`.
  2. **Run-delegated (`computer.execute.run_delegated.agent_sequential.v1`, policies
     `computer.execute.policy.run_delegated.v1` [defaults `16` operations / `1,800s`, `1..16`
     `exact_executable` or `advertised_shell` predicates] and
     `computer.execute.remote_channel.policy.v1`; `ADR-013`, `ADR-016`):** `advertised_shell`
     admits `approval_requirement` in `{"run_delegated", "per_operation"}` (HTTP-selected CLI
     presentation requires `"run_delegated"`), whereas `"per_operation"` is **mandatory** for
     `remote.channel`, `0.1.0` Windows `shell.windows.powershell.desktop.v1` (authorizing each exact
     command), and implicit outer-approval Web Shell turns (`ADR-014`), approved at `T0` (`1..300s`
     TTL, max `1` pending per Run) via CLI TTY, pinned Web Shell presenter (`ADR-017`), or
     single-use remote-channel control proof (`ADR-016`). Every command must be authorized before
     execution, and the active policy determines whether an existing user grant covers that command
     or fresh confirmation is required: in `0.1.0`, `trusted_host` `computer.execute` is
     `RiskClass.CRITICAL` (supporting narrower same-request/presenter repeat consent for an exact
     reviewed command), and any future conversation-scoped auto-approval of non-critical commands
     must determine eligibility strictly from Core-verified contract effects and conversation grant
     scope—**never** from a model's description of a command—keeping `CRITICAL` and unclassified
     commands on their explicit confirmation path.
  3. **Invalidation precedence:** Drift checks evaluate `generation_changed -> binding_changed ->
     policy_changed -> limits_changed`; wrong confirmation phrases invalidate the challenge
     (`presenter_denied`), while malformed or MAC-invalid submissions fail without invalidating a
     live challenge.
- **5-engine 8-table schema and `256`-challenge caps:** All five engines materialize the 8
  `ADR-015` tables (`computer_supervised_challenges`, `computer_supervised_authorities`,
  `computer_execution_operations`, `computer_execution_physical_resource_reservations`,
  `agent_run_sequential_supervised_challenges`, `agent_run_sequential_delegations`,
  `agent_run_sequential_computer_operation_approvals`, `agent_run_sequential_computer_operations`),
  enforcing `<= 256` active (`prepared | approved`) challenges and `<= 1` active per
  `(authority_scope, physical_resource_lock_id)` (`409 approved_exists`) via partial unique indexes
  + triggers on SQLite/PostgreSQL, `core_write_serialization`-locking `BEFORE` triggers on MySQL,
  PL/SQL `COMPOUND TRIGGER`s (`DBMS_LOB.COMPARE`) on Oracle, and `INSTEAD OF` cursor triggers on
  SQL Server.

### 3. `T1` / `T2` Content-Free Event Custody and Derived Physical-Resource Quarantine

- **`T1` before dispatch, `T2` on definite settlement:** Before worker `invoke`, **`T1`** atomically
  appends content-free `kernel.computer.execution.{intent_recorded,run_delegated.intent_recorded}`
  (`source = "kernel.computer.execution"`), inserts `computer_execution_operations` or
  `agent_run_sequential_computer_operations` (`state = "intent_recorded"`), and reserves
  `physical_resource_lock_id` in `computer_execution_physical_resource_reservations` (via SQLite
  triggers or explicit adapter SQL on PostgreSQL/MySQL/Oracle/SQL Server). Definite provider return
  commits **`T2`** (`terminal_recorded`, Run-delegated 3-participant relation
  `core.move.attempted_computer_execution` [`move`, `computer_execution_intent_event`,
  `computer_execution_terminal_event`], and reservation deletion; zero `owns_resource.v1` rows exist
  in `ADR-015`, while artifact approvals use brane `core.agent.computer_artifact_approval` and event
  `kernel.agent.computer_artifact.approval.transitioned`).
- **Derived quarantine (zero `0.1.0` clearance command):** Any post-`T1` crash, socket/liveness loss,
  unconfirmed cancellation, or `T2` commit ambiguity returns `outcome_unknown` (`HTTP 503`, setting
  Run delegations to `quarantined` / `computer_outcome_unknown`) with zero retry.
  `ComputerResourceQuarantine` (`computer.execute.resource_quarantine.v1`) is a **derived read
  model** over canonical `events`, operation tables, and
  `computer_execution_physical_resource_reservations` (no separate quarantine table exists, and
  **zero automatic, startup, CLI, or HTTP quarantine-clearance command exists in `0.1.0`**): an
  unresolved `T1` blocks that `physical_resource_lock_id` with HTTP `423` across restarts for that
  database history unless restored to a clean pre-`T1` backup (`kernel.storage.history_transitioned.v1`;
  `ADR-001`).

### 4. Restart-Stable `computer_selection_id` and Conjunctive `v4 -> v5` Lineage Migration

`computer_selection_id` (`sha256:<64hex>` over `branespace.canonical_json.v1` with
`digest_protocol = "computer.resource.selection_id.v1"` and `{provider_id, provider_plugin_id,
provider_resource_id}`) decouples Saved Profiles (`sequential_trusted_host.v5`,
`sequential_function_tools_trusted_host.v1`; `ADR-013`, `ADR-014`) from per-mount UUIDv4
`resource_reference` handles, resolving fail-closed when **exactly `1`** mounted ready descriptor
matches (`0` -> `unavailable`, `> 1` -> `indeterminate`). Direct computer APIs never accept
`computer_selection_id` or stale references, and legacy compatibility resolution applies strictly to
already-accepted queued `v4` turns. Startup reconciliation upgrades idle `v4` presets
(`computer_resource_reference`) to `v5` (`computer_selection_id`, preserving `default_set`) inside a
nonterminal-turn-guarded CAS transaction **only** when currently live or proven by **both** canonical
`ADR-018` UUIDv5 managed-default provenance **and** unanimous revalidated `kernel.job.created`
binding history (`v1..v3` presets remain read-only historical inspection records).

### 5. Surface Admission, Digests, and Enterprise Cloud-Sandbox Seams (E2B / Modal)

Direct `/api/v1/computer-resources`, `/api/v1/computer-execution-challenges`, and
`/api/v1/computer-executions{/{operation_id}}` (`Cache-Control: no-store`, body `<= 131,072` bytes,
`Idempotency-Key <= 128` bytes distinct from `challenge_token` and bearer, returning metadata-only
duplicates and never replaying `stdout`/`stderr` on `GET .../{operation_id}`) admit `("local.cli",
"local.http")`, `/api/v1/computer-delegation-policy` (`kernel.computer_delegation_policy.replace`,
body `<= 16,384` bytes) admits `("local.http",)` only, direct challenge approval admits
`("local.cli",)` only, Run-delegated execution admits `("local.cli", "local.http")` and
`per_operation` `("remote.channel",)`, and **`managed.http` blocks all `computer.execute` surfaces in
`0.1.0`**. Resource, selection, lock, binding, limit, policy, shell-selection (`{"domain": ...}`),
and HMAC plan commitments use domain-separated `branespace.canonical_json.v1` (`sha256:<64hex>` or
`hmac-sha256:<64hex>`; OS principal probe revisions hash sorted ASCII `json.dumps`, while
`authority_scope` is stored raw UTF-8 `1..8,192` bytes). Because Core binds immutable contract IDs,
`(target_kind, trust_class, principal_class, containment)` descriptor axes,
`physical_resource_lock_id`, and `computer_selection_id`, future cloud sandbox providers (such as E2B
or Modal) plug in as distinct contracts that fail closed when unavailable and **never silently
downgrade to `trusted_host` local execution**.

## Consequences

Local process execution and post-run file acquisition operate under `CRITICAL` TTY/presenter
supervision, 5-engine `256`-challenge serialization, derived post-`T1` physical quarantine, and
restart-stable `computer_selection_id` bindings while retiring `1,222` lines of companion prose.
