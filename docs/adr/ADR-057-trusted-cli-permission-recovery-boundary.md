# ADR-057: Trusted CLI Permission Recovery Boundary

Date: 2026-06-28

## Status

Accepted

## Context

ADR-053 defined permission prompt concepts, promptability criteria, conceptual
prompt lifecycle state names, and recovery semantics without adding prompt
behavior, persistence, recovery commands, HTTP prompt routes, Web Shell
controls, or mutation.

ADR-054 added the first executable promptability projection for the fixed
permission-gated dogfood path:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
source_surface: local_http
diagnostic_source: local_http_capability_invocation_preflight
```

ADR-055 exposed that projection through one authority-verified local HTTP read
endpoint. ADR-056 displayed that diagnostic in the Web Shell as read-only
status.

The system already has a trusted CLI grant mutation path:

```sh
branespace permission-grants grant \
  --caller-plugin-id ai.branespace.system.permission_gate_probe_caller \
  --capability-name system.permission_gate_probe.observe \
  --risk-class high
```

That generic command remains valid and is not replaced by this ADR. The next
small step is to prove that the promptability projection can gate a narrowly
scoped authority-bearing recovery action without adding browser mutation,
HTTP mutation, prompt persistence, prompt events, retry, replay, provider
invocation, idempotency reservation, request envelopes, traces, or generic
recovery.

## Options Considered

### Option A: Pause After Promptability Visibility

Keep promptability visible only through the existing CLI, local HTTP, and Web
Shell read diagnostics.

This is lowest change, but it leaves ADR-053 recovery semantics untested by any
authority-bearing path. The fixed dogfood subject is now sufficiently visible
to exercise one CLI-only recovery command.

### Option B: Add Fixed Trusted CLI Recovery Command

Add one trusted CLI command that recovers only the fixed system permission gate
dogfood subject when current promptability says it is promptable.

This is the chosen option. It reuses the existing durable grant lifecycle,
keeps the subject fixed, and avoids HTTP or browser permission mutation.

### Option C: Add Generic CLI Recovery Command

Let CLI callers choose caller plugin id, capability name, provider id, risk
class, source surface, payload, prompt id, request id, or idempotency key.

This is rejected. Generic recovery would introduce provider routing, payload
privacy, prompt identity, replay, and source-control pressure before the fixed
dogfood path has proven the model.

### Option D: Add Local HTTP Recovery Endpoint

Expose recovery through local HTTP using shell command authority.

This is rejected for this slice. HTTP recovery is a broader authority boundary
than trusted CLI recovery and needs separate design for browser confusion
resistance, authorization, request shaping, response semantics, and non-replay
behavior.

### Option E: Add Web Shell Recovery Control

Add a browser button or control next to the Web Shell promptability display.

This is rejected. Browser permission mutation requires separate user-intent,
trust-presentation, CSRF and confusion-resistance, audit, and disabled-state
design. The Web Shell remains read-only for promptability.

### Option F: Persist Prompt Records And Recover By Prompt Id

Append durable prompt events and let recovery resolve a prompt id.

This is rejected for now. Prompt persistence raises deduplication, retention,
expiration, privacy, identity, and lifecycle questions. ADR-057 recovers from
current bounded promptability facts, not from a new prompt store.

## Decision

Use Option B.

Add a fixed trusted CLI command:

```sh
branespace permission-prompts recover-system-gate
```

The command is authority-bearing because it may create, reuse, or reactivate a
durable permission grant. It is not a prompt presentation, prompt lifecycle
API, approval flow, denied-request retry, or denied-request replay.

Promptability is diagnostic, not authority. The recovery command must treat a
promptable result as a conservative precondition and must route any mutation
through the existing durable permission grant lifecycle.

## Fixed Recovery Subject

ADR-057 recovers only:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
source_surface: local_http
diagnostic_source: local_http_capability_invocation_preflight
selected_risk_class: high
```

The command must not accept request-selected caller, capability, provider,
payload, risk, source surface, prompt id, request id, idempotency key, source
root, or recovery target controls that alter this subject.

## Recovery Eligibility

Recovery may attempt mutation only when the immediately preceding
`inspect_system_permission_gate_promptability(...)` result is trustworthy and
matches the fixed subject:

- `promptability == "promptable"`;
- `selected_risk_class == "high"`;
- `effective_grant_state` is `absent` or `revoked`;
- `missing_subject_facts` is empty;
- caller and capability match the fixed system gate subject;
- selected provider metadata is known;
- there is no database diagnostic error;
- there is no grant-read diagnostic error;
- there is no runtime lifecycle or activation diagnostic error; and
- runtime and source failure counts are zero.

All other states are not recoverable. Active grants are not recoverable through
this command because there is no current denied promptable request to recover.

## Mutation Boundary

Recovery may mutate only by delegating to the existing grant command path in
`branespace/app/services/permissions/commands.py`, equivalent to:

```python
grant_permission(
    home=home,
    caller_plugin_id="ai.branespace.system.permission_gate_probe_caller",
    capability_name="system.permission_gate_probe.observe",
    risk_class="high",
    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    actor_id=actor_id,
)
```

The grant lifecycle remains the durable source of truth. The recovery boundary
must not write SQL directly and must not create a second permission state
machine.

If state changes between promptability inspection and grant mutation, the
existing grant lifecycle result is reported. ADR-057 adds no alternate
recovery ledger, no prompt ledger, and no replay state.

## CLI Contract

Add the command under the existing prompt namespace:

```sh
branespace permission-prompts recover-system-gate \
  [--home PATH] \
  [--plugin-source-root PATH]... \
  [--actor-id ACTOR]
```

Allowed arguments:

- `--home`;
- `--plugin-source-root`; and
- `--actor-id`.

Forbidden arguments include:

- `--caller-plugin-id`;
- `--capability-name`;
- `--provider-id`;
- `--payload-json`;
- `--risk-class`;
- `--source-surface`;
- `--prompt-id`;
- `--request-id`;
- `--idempotency-key`; and
- source-root controls other than the existing setup-only
  `--plugin-source-root`.

The command returns `0` when recovery creates, reuses, or reactivates the fixed
durable grant. It returns non-zero when current promptability is not
recoverable or when validation, database, runtime, or grant command errors
prevent safe recovery.

CLI output should include bounded metadata:

- recovery state, such as `recovered` or `not_recovered`;
- promptability state and reason;
- effective grant state before recovery;
- grant status after successful mutation;
- fixed caller plugin id;
- fixed capability name;
- selected risk class;
- selected provider id when known;
- `already_granted` and `reactivated` from the grant result; and
- actor id only when explicitly supplied.

CLI output must not echo plugin source roots, raw payloads, request headers,
idempotency keys, source paths, provider payloads, event JSON, tracebacks,
authority tokens, settings values, or secrets.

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
- response envelopes;
- idempotency reservation;
- capability invocation traces;
- generic recovery;
- caller, capability, provider, risk, payload, or source-surface controls;
- database migrations;
- new grant lifecycle semantics;
- background workers;
- settings or secrets UI;
- cloud sync;
- marketplace trust; or
- plugin-provided frontend surfaces.

In short: no HTTP recovery routes, no Web Shell recovery controls, no retry or
replay, no idempotency reservation, no capability invocation traces, and no
generic recovery.

## Placement

Application-service recovery composition may live under:

```text
branespace/app/services/permissions/recovery_commands.py
```

The result DTO may live in:

```text
branespace/app/services/permissions/dtos.py
```

CLI parser, runner, and bounded output formatting remain in:

```text
branespace/app/cli/main.py
```

No HTTP route, HTTP schema, HTTP contract, Web Shell bridge, Web Shell contract,
or Web Shell host file is added by this ADR.

## Architecture Guards

Architecture tests should verify:

1. ADR-057 exists and is accepted before implementation.
2. The recovery command is fixed-subject and CLI-only.
3. The recovery service calls `inspect_system_permission_gate_promptability`
   before any grant command.
4. The recovery service delegates mutation to `grant_permission`, not direct
   SQL or a new permission state machine.
5. The CLI exposes `permission-prompts recover-system-gate`.
6. The CLI recovery command accepts only `--home`, `--plugin-source-root`, and
   optional `--actor-id`.
7. The CLI recovery command does not expose caller, capability, provider,
   payload, risk, source surface, prompt id, request id, idempotency, retry,
   replay, approval, or generic source-root controls.
8. HTTP exposes no recovery route.
9. Web Shell exposes no recovery controls.
10. Recovery app-service code does not append prompt events, request
    envelopes, invocation traces, jobs, runs, branes, relations, settings, or
    secrets.

## Consequences

The system gains the first fixed authority-bearing recovery boundary while
keeping recovery trusted-CLI-only.

Recovery remains a grant lifecycle operation gated by current promptability.
Promptability does not become an authorization source, and a promptable result
does not retry, replay, or approve the denied request.

Future ADRs may consider browser recovery, HTTP recovery, prompt persistence,
or generic recovery only after separate authority, user-intent,
confusion-resistance, audit, privacy, and replay designs.
