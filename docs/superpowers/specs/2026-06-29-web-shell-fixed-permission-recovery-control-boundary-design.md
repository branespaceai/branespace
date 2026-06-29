# Web Shell Fixed Permission Recovery Control Boundary Design

Date: 2026-06-29

## Status

Draft for written review. Captures the proposed direction for ADR-059.

## Target ADR

ADR-059: Web Shell Fixed Permission Recovery Control Boundary

## Goal

Add one temporary Web Shell dogfood control that invokes the fixed local HTTP
permission recovery command from ADR-058 when the existing fixed promptability
panel says the system permission gate subject is currently promptable.

The control must answer one narrow browser-surface question:

```text
Can the temporary Web Shell exercise the fixed recovery command when the fixed
promptability diagnostic says recovery is currently appropriate?
```

It must not become final Web Shell architecture, a generic permission UI, a
prompt lifecycle implementation, a grant/revoke surface, a retry/replay
mechanism, prompt persistence, a provider trust UI, a settings surface, a
secret surface, or broad frontend permission UX.

## Current State

ADR-053 defined permission prompt concepts, promptability criteria, conceptual
prompt lifecycle state names, and recovery semantics without adding prompt
behavior, prompt persistence, recovery commands, HTTP prompt routes, browser
controls, or mutation.

ADR-054 added the first executable fixed promptability projection and exposed
it through a trusted CLI diagnostic:

```sh
branespace permission-prompts inspect-system-gate
```

ADR-055 exposed the same fixed promptability diagnostic through an
authority-verified local HTTP read endpoint:

```http
GET /api/v1/permission-promptability/system-gate
Authorization: Bearer <local shell command authority token>
```

ADR-056 displayed that diagnostic in the current Web Shell as read-only
status.

ADR-057 added one fixed trusted CLI recovery command:

```sh
branespace permission-prompts recover-system-gate
```

ADR-058 added one fixed local HTTP recovery command:

```http
POST /api/v1/permission-recovery/system-gate
Authorization: Bearer <local shell command authority token>
```

The current `shell/web` source is a temporary local inspection and dogfood
surface. It is not the real final Web Shell. The final shell is expected to
come from a separate project later, after it is stable enough to fit into this
repository. Until then, changes under `shell/web` should stay diagnostic,
narrow, replaceable, and easy to remove or adapt.

The promptability panel currently reads and renders bounded ADR-055 metadata.
It has command authority access through the existing local shell authority
handoff. It has no recovery bridge, recovery contract, recovery button, prompt
persistence, retry, replay, grant/revoke controls, or generic permission
controls.

## Recommendation

Add ADR-059 as a fixed Web Shell recovery control boundary.

Use Option B:

```text
Add one recovery action inside PermissionPromptabilityPanel, hidden unless the
current fixed promptability snapshot is promptable.
```

The action calls only:

```http
POST /api/v1/permission-recovery/system-gate
Authorization: Bearer <local shell command authority token>
```

The action must not send a request body, query string, idempotency key, caller
plugin id, capability name, provider id, risk class, actor id, prompt id,
request id, source roots, payload, command origin, grant status, settings, or
secrets.

After the recovery request completes, the panel should refresh promptability.
It must not retry or replay the denied capability invocation. The existing
capability invocation dogfood control remains the only browser affordance for
submitting the fixed capability invocation again.

## Options Considered

### Option A: Do Nothing In The Web Shell

Keep recovery available only through CLI and fixed local HTTP.

This preserves the smallest browser surface, but the temporary promptability
panel cannot dogfood the recovery command it now explains. Developers must
leave the Web Shell to complete the fixed denial -> promptability -> recovery
-> resubmission loop.

### Option B: Add One Hidden-Until-Promptable Fixed Recovery Control

Add one authority-gated recovery action inside the existing promptability
panel. Render it only when:

- command authority is available;
- a promptability snapshot exists;
- `promptability === "promptable"`;
- no promptability read is in flight; and
- no recovery request is in flight.

This is the recommended option. It completes the fixed dogfood loop with the
least browser authority and the least UI weight. Hiding the control unless the
fixed subject is promptable avoids suggesting generic permission management.

### Option C: Add A Separate Recovery Panel

Add a new panel dedicated to recovery state and actions.

This is rejected. A separate panel makes recovery feel like a durable product
feature in the temporary shell. The current milestone needs a dogfood control,
not a permission-management area.

### Option D: Add Generic Browser Permission Management

Let the browser choose caller, capability, provider, risk, prompt id, request
id, actor, grant status, source roots, or grant/revoke operations.

This is rejected. It is a broad permission management surface and requires
separate prompt persistence, provider trust, audit, user-intent, privacy, and
final shell design.

### Option E: Add Recovery With Automatic Retry Or Replay

After recovery, replay the prior denied request or retry the system permission
gate invocation automatically.

This is rejected. Recovery changes permission grant state only. The denied
command must be submitted again through the normal capability invocation path.

## Browser Contract

Create a bounded TypeScript contract:

```text
shell/web/src/contracts/permissionRecovery.ts
```

The response interface should contain only:

```ts
export interface PermissionRecoveryResponse {
  recoveryState: string;
  recoveryReason: string;
  callerPluginId: string;
  capabilityName: string;
  selectedProviderId: string | null;
  selectedRiskClass: string | null;
  promptability: string;
  promptabilityReason: string;
  effectiveGrantStateBefore: string;
  grantStatus: string | null;
  grantedBy: string | null;
  grantedAt: string | null;
  alreadyGranted: boolean;
  reactivated: boolean;
}
```

The parser should validate the response object and map snake_case HTTP fields
to camelCase shell fields.

The contract must not contain:

- `appHome`;
- `commandName`;
- `commandOrigin`;
- authority tokens;
- idempotency keys;
- prompt ids;
- request ids;
- source paths;
- plugin source roots;
- raw grant rows;
- raw event payloads;
- provider payloads;
- response envelopes;
- stack traces;
- settings values; or
- secret values.

## Browser Bridge

Create a narrow bridge client:

```text
shell/web/src/bridge/permissionRecoveryClient.ts
```

The bridge should expose:

```ts
export async function recoverPermissionGate(options: {
  authorityToken: string;
  apiBase?: string;
  signal?: AbortSignal;
}): Promise<PermissionRecoveryResponse>
```

It must call exactly:

```text
/api/v1/permission-recovery/system-gate
```

The request must:

- use `POST`;
- set `Accept: application/json`;
- set `Authorization: Bearer <authorityToken>`;
- use `credentials: "omit"`;
- use `cache: "no-store"`;
- include no request body;
- include no `Content-Type` header;
- include no `Idempotency-Key`; and
- include no query string.

The existing `postJson` helper is not an ideal fit because it requires a JSON
body and `Content-Type`. ADR-059 should add a tiny bodyless POST helper to
`apiClient.ts` or keep the bodyless fetch logic local to
`permissionRecoveryClient.ts`. Prefer the smallest implementation that avoids
sending a body to the ADR-058 route.

The bridge must not accept caller, capability, provider, risk, payload, actor,
prompt id, request id, source root, command origin, or grant status controls.

## Promptability Panel

Modify only the existing panel:

```text
shell/web/src/host/PermissionPromptabilityPanel.tsx
```

Do not create a separate recovery panel.

The panel should add recovery state:

- recovery loading flag;
- latest bounded recovery result;
- latest bounded recovery error; and
- a sequence guard so stale recovery responses do not overwrite newer state.

The recovery action should be visible only when:

```text
authorityAvailable()
snapshot() is defined
snapshot().promptability === "promptable"
!loading()
!recoveryLoading()
```

The action should:

1. get the existing command authority token;
2. call `recoverPermissionGate({ authorityToken })`;
3. store the bounded recovery result or bounded error;
4. refresh promptability after the recovery attempt; and
5. leave capability invocation retry to the existing dogfood invocation
   control.

The panel must not add:

- forms;
- text inputs;
- selects;
- caller/capability/provider/risk controls;
- prompt id controls;
- request id controls;
- grant/revoke controls;
- retry/replay controls;
- browser storage;
- route strings outside the recovery bridge;
- direct `fetch` calls outside the recovery bridge;
- `Idempotency-Key`; or
- final shell UX assumptions.

## Shell Root

`ShellRoot` should continue to mount the promptability panel as it does today.
It should not import the recovery bridge, recovery response contract, route
string, authorization header construction, idempotency keys, or recovery
request details.

The recovery behavior belongs inside the promptability panel and bridge
client, not in the shell composition root.

## Styling

Any CSS change should be minimal and local to existing dogfood panel styles.

Allowed:

- a compact action row inside the existing panel;
- an existing button class;
- an existing status message style;
- small spacing if required.

Rejected:

- landing-page style treatment;
- modal prompt UX;
- wizard UX;
- new global design system primitives;
- animations;
- broad layout changes; and
- final product shell visual assumptions.

## Error Handling

Errors should be bounded and local:

- missing authority: keep the existing command-authority unavailable state;
- network failure: reuse the existing API client error wording style;
- HTTP failure: show only bounded HTTP status text;
- malformed response: show bounded invalid JSON or response-shape text;
- not promptable after click: render the recovery response as
  `not_recovered` and refresh promptability.

Errors must not echo authority tokens, request bodies, idempotency keys, source
paths, provider payloads, event JSON, tracebacks, settings, or secrets.

## Architecture Guard Expectations

Add or update architecture tests to enforce:

1. ADR-059 exists and is accepted.
2. `shell/web/src/bridge/permissionRecoveryClient.ts` is the only Web Shell
   source file containing `/api/v1/permission-recovery/system-gate`.
3. The recovery bridge uses `POST` with an `Authorization` header and no body,
   no query string, no `Idempotency-Key`, no `Content-Type`, no caller,
   capability, provider, risk, payload, actor, prompt id, request id, source
   root, retry, or replay controls.
4. The browser recovery contract contains only bounded ADR-058 fields and no
   app home, command name, command origin, raw grant rows, raw events, headers,
   tokens, request data, source paths, settings, or secrets.
5. `PermissionPromptabilityPanel` imports the recovery bridge and contract but
   hides the recovery control unless `snapshot().promptability ===
   "promptable"`.
6. The panel refreshes promptability after recovery.
7. `ShellRoot` does not reference the recovery route, bridge function,
   response contract, headers, idempotency, body, prompt id, request id, retry,
   or replay controls.
8. No separate recovery panel, generic permission management browser
   component, grant/revoke control, prompt store, browser storage, or final
   shell recovery surface is introduced.

## Testing Plan

Implementation should use TDD:

1. Add architecture guard tests in red state for ADR-059 and Web Shell
   recovery boundaries.
2. Add TypeScript contract parser tests or architecture-level parser shape
   guards in red state.
3. Add bridge tests or architecture guards proving a bodyless fixed POST
   request.
4. Add panel tests or static architecture checks proving hidden-unless-
   promptable behavior and promptability refresh after recovery.
5. Implement the smallest code needed to pass.
6. Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

Before merge, run the full project verification:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

## Non-Goals

ADR-059 must not add:

- final Web Shell architecture;
- spatial shell behavior;
- generic permission management;
- grant/revoke browser controls;
- prompt persistence;
- prompt ids;
- recovery history;
- recovery events;
- prompt events;
- request retry;
- request replay;
- idempotency reservation;
- source-root controls;
- provider trust presentation;
- settings mutation;
- secrets mutation;
- marketplace behavior;
- cloud sync;
- background workers;
- jobs, runs, moves, branes, or relations; or
- database migrations.

## Open Questions

None for this boundary. The recovery control should be hidden unless the fixed
promptability snapshot is `promptable`.
