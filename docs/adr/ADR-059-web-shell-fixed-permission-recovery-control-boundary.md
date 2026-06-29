# ADR-059: Web Shell Fixed Permission Recovery Control Boundary

Date: 2026-06-29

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
endpoint. ADR-056 displayed that diagnostic in the current Web Shell as
read-only status. ADR-057 added one fixed trusted CLI recovery command.
ADR-058 added one fixed authority-verified local HTTP recovery command:

```http
POST /api/v1/permission-recovery/system-gate
Authorization: Bearer <local shell command authority token>
```

The current `shell/web` source is a temporary local inspection and dogfood
surface. It is not the final branespace Web Shell architecture, and it must not
accumulate durable product UX, broad frontend permission management, or spatial
shell assumptions. Its purpose in this milestone is to exercise the local
HTTP, command authority, plugin, capability, permission, and recovery
boundaries from a browser-like surface while staying replaceable.

The next smallest step is to let this temporary shell exercise the fixed
ADR-058 recovery command after the fixed promptability panel reports that the
subject is promptable. This still must not become a generic permission UI,
prompt system, replay mechanism, or final shell design.

## Options Considered

### Option A: Keep Recovery Out Of The Web Shell

Keep recovery available only through the trusted CLI and fixed local HTTP
endpoint.

This preserves the smallest browser surface. It also leaves the promptability
panel unable to complete the fixed dogfood loop it displays, so developers
must switch back to CLI or manual HTTP calls to test recovery.

### Option B: Add One Hidden-Until-Promptable Fixed Recovery Control

Add one authority-gated Web Shell control inside the existing promptability
panel. The control is rendered only when the current fixed promptability
snapshot is `promptable`. It calls only:

```http
POST /api/v1/permission-recovery/system-gate
```

It sends no body, no query string, no `Idempotency-Key`, and no caller,
capability, provider, risk, actor, prompt id, request id, or payload controls.

This is the chosen option. It completes the fixed permission dogfood recovery
loop without introducing a general browser permission surface. Hiding the
control unless promptable keeps the temporary shell from implying generic
permission management.

### Option C: Add A Separate Recovery Panel

Add a dedicated Web Shell recovery panel with its own state and visible
disabled recovery affordances.

This is rejected. A separate panel gives recovery too much product weight in a
temporary shell and makes the current browser surface look like a permission
management area.

### Option D: Add Generic Browser Permission Management

Let the browser choose caller plugin id, capability name, provider id, risk
class, actor id, prompt id, source roots, or grant/revoke actions.

This is rejected. It would turn a fixed dogfood boundary into a generic
permission management UI before branespace has prompt persistence, provider
trust presentation, durable user intent, audit design, or final shell
architecture.

### Option E: Add Recovery With Retry Or Replay

After recovery, automatically retry the denied capability invocation or replay
the prior request.

This is rejected. ADR-053 and ADR-058 explicitly keep recovery separate from
retry and replay. Recovery changes durable grant state only; the denied action
must be submitted again through the normal invocation path.

## Decision

Use Option B.

Add one temporary Web Shell dogfood control inside the existing permission
promptability panel. The control may appear only when:

- local command authority is available;
- the fixed promptability snapshot exists;
- `promptability === "promptable"`;
- no promptability read is in flight; and
- no recovery command is in flight.

The control calls the fixed ADR-058 endpoint through a narrow bridge client.
After the call completes, the panel refreshes promptability. A successful
recovery should normally move the subsequent promptability snapshot to
`not_promptable` with an active grant state. The shell must not automatically
retry or replay the denied invocation.

## Shell Contract

The Web Shell may add a bounded browser-side recovery contract:

```text
shell/web/src/contracts/permissionRecovery.ts
```

The contract may expose only these ADR-058 response fields:

- `recoveryState`;
- `recoveryReason`;
- `callerPluginId`;
- `capabilityName`;
- `selectedProviderId`;
- `selectedRiskClass`;
- `promptability`;
- `promptabilityReason`;
- `effectiveGrantStateBefore`;
- `grantStatus`;
- `grantedBy`;
- `grantedAt`;
- `alreadyGranted`; and
- `reactivated`.

It must not expose or retain:

- app home;
- command name;
- command origin;
- local file paths;
- plugin source roots;
- request headers;
- request bodies;
- authority tokens;
- idempotency keys;
- prompt ids;
- request ids;
- raw grant rows;
- raw event payloads;
- tracebacks;
- provider payloads or responses;
- settings values; or
- secret values.

## Shell Bridge

The Web Shell may add:

```text
shell/web/src/bridge/permissionRecoveryClient.ts
```

The bridge may call only:

```text
/api/v1/permission-recovery/system-gate
```

The bridge must:

- require the existing local shell command authority token;
- send `Authorization: Bearer <authorityToken>`;
- send `Accept: application/json`;
- use `POST`; and
- parse only the bounded recovery response.

The bridge must not:

- attach `Idempotency-Key`;
- attach a request body;
- attach a query string;
- accept caller, capability, provider, risk, payload, actor, prompt id,
  request id, source root, command origin, or grant status controls;
- read from browser storage;
- write to browser storage;
- call capability invocation routes;
- retry or replay denied requests; or
- infer promptability locally.

If the existing generic `postJson` helper requires a body or content type, the
implementation should use a smaller bodyless POST helper or a direct bounded
fetch in the recovery bridge. It must not send `{}` merely to satisfy a helper
when the ADR-058 HTTP contract says the route binds no request body.

## UI Boundary

`PermissionPromptabilityPanel` may include one recovery action near the
promptability result. The action must be hidden unless the current snapshot is
promptable. The panel may show a compact bounded recovery result after a call.

The panel must not add:

- forms;
- text inputs;
- selects;
- caller/capability/provider/risk controls;
- prompt id controls;
- request replay controls;
- grant/revoke controls;
- settings controls;
- secret controls;
- browser storage;
- route strings outside the bridge client; or
- final product-shell UX assumptions.

The control text should make the fixed dogfood nature clear without adding
feature explanation prose throughout the UI. The current Web Shell remains a
temporary diagnostic surface, not a final shell architecture.

## Recovery Behavior

When the recovery action is invoked:

1. the panel must require the existing command authority token;
2. the bridge must call the fixed recovery endpoint without a body;
3. the panel may render the bounded recovery result;
4. the panel must refresh promptability after the recovery attempt; and
5. the panel must leave any capability invocation retry to the existing
   capability invocation dogfood control.

Network, HTTP, malformed response, or unavailable-authority errors should be
displayed as bounded local status text. Errors must not echo authority tokens,
request bodies, idempotency keys, source paths, provider payloads, raw event
JSON, or stack traces.

## Architecture Guards

Architecture tests should verify:

1. ADR-059 exists and is accepted before implementation.
2. The Web Shell recovery bridge references exactly
   `/api/v1/permission-recovery/system-gate`.
3. The bridge uses `POST` with only `Authorization` and `Accept` headers and
   no body, query string, `Idempotency-Key`, prompt id, request id, caller,
   capability, provider, risk, actor, source-root, payload, retry, or replay
   controls.
4. The recovery response contract contains only bounded ADR-058 fields and no
   app home, command origin, command name, request data, raw grant rows, raw
   event data, source paths, provider payloads, settings, or secrets.
5. `PermissionPromptabilityPanel` gates the recovery action on an existing
   promptable snapshot and command authority.
6. The control is hidden when the snapshot is absent or not promptable.
7. The panel refreshes promptability after a recovery attempt.
8. `ShellRoot` does not import route strings, bridge internals, authority
   headers, idempotency keys, or recovery request details.
9. No separate recovery panel, generic permission management component,
   grant/revoke browser control, prompt persistence, retry, replay, or browser
   storage is introduced.

## Consequences

The temporary Web Shell gains the smallest browser-visible recovery dogfood
control for the fixed system permission gate path.

This does not create final shell architecture. It does not add generic
permission management. It does not persist prompts. It does not make
promptability authority. It does not replay denied requests. It simply lets the
temporary shell exercise the fixed ADR-058 command when the fixed ADR-056
promptability display says recovery is currently appropriate.

Future ADRs may replace this temporary control, add prompt persistence, design
final permission UX, or integrate with the real Web Shell project only after
separate authority, trust-presentation, audit, privacy, and lifecycle designs.
