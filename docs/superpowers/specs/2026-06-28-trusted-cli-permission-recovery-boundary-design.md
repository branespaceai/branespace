# Trusted CLI Permission Recovery Boundary Design

Date: 2026-06-28

## Status

Draft for written review. Captures the proposed direction for ADR-057.

## Target ADR

ADR-057: Trusted CLI Permission Recovery Boundary

## Goal

Add the first fixed, trusted CLI recovery command for the permission-gated
dogfood path.

The command should answer one authority-bearing question:

```text
If the fixed system permission gate denial is currently promptable, create the
durable permission grant needed to recover it.
```

This must remain a narrow CLI-only boundary. It must not add HTTP mutation, Web
Shell controls, prompt persistence, prompt events, retry, replay, provider
invocation, idempotency reservation, request envelopes, or generic recovery.

## Current State

ADR-053 defined permission prompt concepts, promptability criteria, conceptual
prompt lifecycle state names, and recovery semantics without adding prompt
behavior, prompt persistence, recovery commands, HTTP prompt routes, browser
controls, or mutation.

ADR-054 added the first executable fixed promptability projection and exposed
it only through a trusted CLI diagnostic:

```sh
branespace permission-prompts inspect-system-gate
```

ADR-055 exposed the same fixed promptability diagnostic through an
authority-verified local HTTP read endpoint:

```http
GET /api/v1/permission-promptability/system-gate
Authorization: Bearer <local shell command authority token>
```

ADR-056 displayed that diagnostic in the Web Shell as read-only status.

The existing durable permission grant mutation path is already present:

```sh
branespace permission-grants grant \
  --caller-plugin-id ai.branespace.system.permission_gate_probe_caller \
  --capability-name system.permission_gate_probe.observe \
  --risk-class high
```

That generic grant command is trusted CLI only and records durable grant state
through the grant lifecycle. It does not require promptability first. ADR-057
should not replace it. The new boundary should dogfood promptability by adding
a fixed recovery command that proves the read projection can safely gate a
small authority-bearing action.

## Recommendation

Add ADR-057 as a trusted CLI-only recovery boundary.

Use a fixed command:

```sh
branespace permission-prompts recover-system-gate
```

Allowed setup and audit arguments:

- `--home`;
- `--plugin-source-root`; and
- `--actor-id`.

Forbidden subject and request controls:

- `--caller-plugin-id`;
- `--capability-name`;
- `--provider-id`;
- `--payload-json`;
- `--risk-class`;
- `--source-surface`;
- `--prompt-id`;
- `--request-id`;
- `--idempotency-key`; and
- any source-root controls other than the existing explicit
  `--plugin-source-root` setup argument.

The command should:

1. run `inspect_system_permission_gate_promptability(...)`;
2. refuse to mutate unless `promptability == "promptable"`;
3. verify the fixed bounded recovery facts, especially selected risk `high` and
   effective grant state `absent` or `revoked`;
4. call the existing durable grant command path for the fixed caller and
   capability;
5. print bounded recovery and grant metadata; and
6. require the user to re-run the denied capability request through the normal
   invocation path.

## Options Considered

### Option A: Pause After Promptability Visibility

Do not add recovery yet. Keep promptability visible through CLI, HTTP, and Web
Shell read diagnostics only.

This is lowest risk, but leaves the recovery vocabulary untested by any
authority-bearing path. The project has now proven promptability as a bounded
diagnostic; a fixed trusted CLI recovery command is the next smallest way to
prove it can safely gate mutation.

### Option B: Add Fixed Trusted CLI Recovery Command

Add one fixed command that recovers only the system permission gate dogfood
subject after promptability says it is currently promptable.

This is the recommended option. It stays in trusted CLI, reuses the existing
grant lifecycle mutation, keeps the subject fixed, and avoids browser or HTTP
permission mutation.

### Option C: Add Generic CLI Recovery Command

Let CLI callers choose caller plugin id, capability name, provider id, risk
class, source surface, payload, prompt id, or request id.

This is rejected. Generic recovery would create source, provider routing,
payload privacy, prompt identity, and replay pressure before the fixed dogfood
path has proven the model.

### Option D: Add Local HTTP Recovery Endpoint

Expose recovery through local HTTP using shell command authority.

This is rejected for now. HTTP recovery is a broader authority boundary than
trusted CLI recovery and needs a separate design for browser confusion
resistance, authorization, request shaping, response semantics, and non-replay
behavior.

### Option E: Add Web Shell Recovery Control

Add a button next to the Web Shell promptability display.

This is rejected. Browser permission mutation requires separate user-intent,
trust-presentation, CSRF/confusion, audit, and disabled-state design. The Web
Shell should remain read-only until an explicit browser recovery ADR exists.

### Option F: Persist Prompt Records And Recover By Prompt Id

Append durable prompt events and let recovery resolve a prompt id.

This is rejected for this slice. Prompt persistence raises deduplication,
retention, expiration, privacy, and lifecycle questions. ADR-057 should recover
from current bounded promptability facts, not from a new prompt store.

## Decision

Use Option B.

Add a fixed trusted CLI command:

```sh
branespace permission-prompts recover-system-gate
```

The command is authority-bearing because it may create or reactivate a durable
permission grant. It is not a prompt, prompt presentation, or request replay.

## Fixed Recovery Subject

ADR-057 recovers only the fixed permission-gated dogfood subject:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
source_surface: local_http
diagnostic_source: local_http_capability_invocation_preflight
selected_risk_class: high
```

The command must not accept request-selected caller, capability, provider,
payload, risk, source surface, prompt id, request id, idempotency key, or
generic source-root controls.

## Recovery Eligibility

Recovery is allowed only when the immediately preceding promptability
inspection returns:

- `promptability == "promptable"`;
- `selected_risk_class == "high"`;
- `effective_grant_state` is `absent` or `revoked`;
- `missing_subject_facts` is empty;
- no database, runtime, source, or grant-read diagnostic error affects
  trustworthiness; and
- caller and capability facts match the fixed system gate subject.

All other promptability states must return a bounded refusal and must not call
the grant command path.

Examples of non-recoverable states:

- active grant already exists;
- grant state unavailable;
- selected provider metadata unavailable;
- caller inactive;
- caller does not declare the capability;
- selected risk class is not `high`;
- database missing or unreadable;
- runtime loading diagnostics unavailable;
- grant read error;
- promptability is `not_promptable`; or
- required subject facts are missing.

## Mutation Boundary

ADR-057 may create or reactivate a permission grant only by delegating to the
existing grant lifecycle command path, equivalent to:

```text
grant_permission(
    caller_plugin_id="ai.branespace.system.permission_gate_probe_caller",
    capability_name="system.permission_gate_probe.observe",
    risk_class="high",
    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    actor_id=<optional actor id>,
)
```

The grant lifecycle remains the durable source of truth. No prompt event,
recovery event, request event, invocation trace, or replay record is added in
this ADR.

The grant service remains responsible for idempotent active-grant behavior and
revoked-grant reactivation semantics. If state changes between promptability
inspection and grant mutation, the existing grant lifecycle result should be
reported without creating a second permission system.

## CLI Contract

Add a trusted CLI command under the existing prompt namespace:

```sh
branespace permission-prompts recover-system-gate \
  [--home PATH] \
  [--plugin-source-root PATH]... \
  [--actor-id ACTOR]
```

Exit behavior:

- return `0` when recovery creates, reuses, or reactivates the durable grant;
- return non-zero when promptability is not currently recoverable;
- return non-zero for validation, missing home, database, runtime, or grant
  command errors.

Output should be bounded and should include:

- recovery state, such as `recovered` or `not_recovered`;
- promptability state and reason;
- effective grant state before recovery;
- grant status after recovery when mutation succeeds;
- whether an active grant already existed or a revoked grant was reactivated,
  using existing grant command result fields when available;
- fixed caller plugin id;
- fixed capability name;
- selected risk class;
- selected provider id when known; and
- actor id only when explicitly supplied.

Output must not echo plugin source roots, raw payloads, request headers,
idempotency keys, source paths, provider payloads, event JSON, tracebacks,
authority tokens, settings values, or secrets.

## Application Service Shape

Add a small transport-neutral recovery command under the permissions
application-service area, likely:

```text
branespace/app/services/permissions/recovery_commands.py
```

Potential API:

```python
recover_system_permission_gate_prompt(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path] = (),
    command_origin: str | None,
    actor_id: str | None = None,
) -> PermissionRecoveryCommandResult
```

The recovery command may compose:

1. `inspect_system_permission_gate_promptability(...)`; and
2. the existing `grant_permission(...)` path in
   `branespace/app/services/permissions/commands.py`.

It should not duplicate grant persistence logic or write SQL directly. SQL and
SQLite remain confined to `branespace/data_layer`.

The result DTO should be bounded and should not expose raw promptability
payloads, source roots, tracebacks, database internals, request envelopes, or
provider payloads.

## Non-Goals

ADR-057 does not add:

- HTTP recovery routes;
- Web Shell recovery controls;
- browser permission mutation;
- prompt persistence;
- prompt lifecycle events;
- prompt ids;
- recovery ids;
- durable recovery events;
- retry or replay of denied requests;
- provider invocation;
- request envelopes;
- idempotency reservation;
- capability invocation traces;
- generic recovery;
- caller/capability/provider/risk/payload/source-surface controls;
- database migrations;
- new grant lifecycle semantics;
- background workers;
- settings or secrets UI;
- cloud sync;
- marketplace trust; or
- plugin-provided frontend surfaces.

## Package Boundaries

- `app/services/permissions` may own the recovery command DTO and service
  composition.
- The existing grant lifecycle command remains the only permission mutation
  implementation used by recovery.
- CLI code formats bounded output and maps command errors to exit codes.
- `kernel` must not import app, HTTP, data-layer, CLI, shell, or plugin source.
- `data_layer` remains the only owner of SQL and SQLite code.
- `surfaces/http` must not gain recovery routes.
- `shell/web` must remain read-only for promptability and must not gain
  recovery controls.
- top-level `plugins/` remains an inert source catalog and is not imported by
  Python source.

## Architecture Guards

Architecture tests should verify:

1. ADR-057 exists and is accepted before implementation.
2. The recovery command is fixed-subject and CLI-only.
3. The recovery service calls `inspect_system_permission_gate_promptability`
   before any grant command.
4. The recovery service delegates mutation to `grant_permission` or the
   existing grant lifecycle path, not direct SQL.
5. The CLI exposes `permission-prompts recover-system-gate`.
6. The CLI recovery command accepts only `--home`, `--plugin-source-root`, and
   optional `--actor-id`.
7. The CLI recovery command does not expose caller, capability, provider,
   payload, risk, source surface, prompt id, request id, idempotency, or
   source-root controls beyond setup plugin source roots.
8. HTTP exposes no recovery route.
9. Web Shell exposes no recovery controls.
10. Recovery app-service code does not append prompt events, request envelopes,
    invocation traces, jobs, runs, branes, relations, settings, or secrets.
11. Runtime promptability symbols remain confined to accepted ADR-054 through
    ADR-057 files.

## Testing Strategy

Focused tests should cover:

1. Before grant, with the provider and caller active, recovery returns success
   and creates an active high-risk grant for the fixed caller/capability.
2. After recovery, the fixed promptability inspection returns
   `not_promptable` with effective grant state `active`.
3. After revoke, recovery reactivates the revoked grant and reports
   reactivation through bounded output.
4. If promptability is `not_promptable`, recovery returns non-zero and does not
   append a grant event.
5. Missing database returns non-zero and does not create a home or database.
6. Grant-read diagnostic errors refuse recovery and do not mutate.
7. CLI output does not echo plugin source roots or request payload data.
8. CLI parser rejects or does not expose generic caller/capability/provider,
   payload, risk, source surface, prompt id, request id, idempotency, or Web
   Shell controls.
9. Existing denied local HTTP behavior remains unchanged: recovery does not
   retry the original request, reserve idempotency, create request envelopes,
   append traces, or invoke providers.

Full verification before merge should include:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

## Acceptance Criteria

ADR-057 is ready for implementation planning when:

1. The design is reviewed and approved.
2. The accepted ADR scope is CLI-only recovery for the fixed system gate
   promptability subject.
3. The recovery command is explicitly gated by current promptability.
4. The only mutation is the existing durable grant lifecycle path.
5. HTTP and Web Shell recovery remain out of scope.
6. Retry, replay, prompt persistence, prompt events, idempotency, envelopes,
   traces, provider invocation, and generic recovery remain out of scope.

## Open Questions

None. The proposed slice is intentionally fixed-subject and trusted CLI only.
