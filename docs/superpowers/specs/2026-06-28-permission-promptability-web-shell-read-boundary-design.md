# Permission Promptability Web Shell Read Boundary Design

Date: 2026-06-28

## Status

Draft for written review. Captures the approved direction for ADR-056.

## Target ADR

ADR-056: Permission Promptability Web Shell Read Boundary

## Goal

Display the existing ADR-055 local HTTP promptability diagnostic in the Web
Shell as a fixed, read-only status panel.

The panel should answer one fixed question for the local user:

```text
Is the first-party permission gate dogfood denial currently promptable?
```

It must not become a permission prompt, recovery flow, grant/revoke surface,
generic promptability inspector, provider selector, source-root selector, or
browser permission management UX.

## Current State

ADR-053 defined promptability and recovery vocabulary without adding prompt
behavior, persistence, HTTP prompt routes, browser controls, or mutation.

ADR-054 added the first executable promptability projection:

```python
inspect_system_permission_gate_promptability(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path] = (),
) -> PermissionPromptabilityInspectionResult
```

ADR-055 exposed that projection through one local HTTP read endpoint:

```http
GET /api/v1/permission-promptability/system-gate
Authorization: Bearer <local shell command authority token>
```

The endpoint is fixed to:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
source_surface: local_http
diagnostic_source: local_http_capability_invocation_preflight
```

The Web Shell currently displays:

- local node status;
- the fixed capability probe and its local HTTP preflight diagnostics;
- the fixed permission decision for the permission gate dogfood path; and
- the permission grant audit.

The Web Shell deliberately has no permission promptability display yet and no
grant, revoke, approval, recovery, replay, prompt persistence, or browser
permission controls.

## Recommendation

Add ADR-056 as a Web Shell read-only display boundary over ADR-055.

Use a new fixed Web Shell contract, bridge client, and host panel:

```text
shell/web/src/contracts/permissionPromptability.ts
shell/web/src/bridge/permissionPromptabilityClient.ts
shell/web/src/host/PermissionPromptabilityPanel.tsx
```

Mount the panel from `ShellRoot` near the existing permission diagnostics. The
panel should use the already bootstrapped local shell command authority token,
because ADR-055 requires local command authority for this diagnostic. It should
not create a new authority handoff path.

The panel may manually refresh. It must not accept caller, capability,
provider, payload, risk, actor, source-root, prompt id, request envelope, or
idempotency controls.

## Options Considered

### Option A: Keep Promptability Out Of The Web Shell

Leave promptability visible only through the app-service query, trusted CLI,
and local HTTP endpoint.

This is the lowest-change path, but it leaves the newly accepted local HTTP
read contract invisible in the shell and forces developers to correlate the
permission decision, preflight, and grant audit panels by hand.

### Option B: Add A Fixed Read-Only Promptability Panel

Add a compact Web Shell panel that calls ADR-055 for the fixed system gate
subject and renders bounded promptability metadata.

This is the recommended option. It follows the established cadence: app-service
and CLI projection first, local HTTP read boundary second, and Web Shell read
display third. It keeps browser behavior diagnostic only and does not add
authority-bearing permission actions.

### Option C: Fold Promptability Into The Existing Permission Decision Panel

Fetch promptability from inside the `PermissionDecisionPanel` and add a row or
small section there.

This would reduce one visible panel, but it mixes two different contracts. The
permission decision read does not require command authority, while ADR-055 does.
Combining them would either make the permission decision panel authority-aware
or hide promptability fetch failures inside an unrelated display.

### Option D: Add Web Shell Prompt Or Recovery Controls

Let a promptable result start a grant, approval, recovery, retry, replay, or
prompt-persistence flow.

This is rejected. Promptability is diagnostic, not authority. Recovery and
browser permission mutation require separate user-intent, audit,
confusion-resistance, replay, and authorization designs.

### Option E: Add A Generic Promptability Inspector

Let the browser choose caller plugin id, capability name, provider id, source
surface, risk class, payload, actor, or source roots.

This is rejected. ADR-054 and ADR-055 intentionally fixed the subject. A
generic inspector would expand provider routing, payload privacy, source-root,
and permission-management surface area before the fixed dogfood path has fully
settled.

## Decision

Use Option B.

Add a fixed Web Shell diagnostic over:

```http
GET /api/v1/permission-promptability/system-gate
Authorization: Bearer <local shell command authority token>
```

The Web Shell display is a read-only projection of ADR-055. It does not
classify promptability locally and does not infer authority from the displayed
result.

## Shell Read Contract

Add a browser-side contract module:

```text
shell/web/src/contracts/permissionPromptability.ts
```

It should parse the ADR-055 response shape into camelCase TypeScript values:

- `appHome`;
- `sourceSurface`;
- `diagnosticSource`;
- `callerPluginId`;
- `capabilityName`;
- `requestedProviderId`;
- `selectedProviderId`;
- `selectedProviderPluginId`;
- `selectedCapabilityName`;
- `selectedRiskClass`;
- `preflightState`;
- `preflightReason`;
- `admissionState`;
- `admissionReason`;
- `permissionAllowed`;
- `permissionReason`;
- `callerActive`;
- `callerDeclaresCapability`;
- `handlerReady`;
- `effectiveGrantState`;
- `promptability`;
- `promptabilityReason`;
- `missingSubjectFacts`;
- `databaseError`;
- `grantReadError`;
- `runtimeLifecycleError`;
- `runtimeActivationError`;
- `runtimeFailedImportCount`;
- `runtimeFailedEntrypointCount`;
- `runtimeFailedProviderValidationCount`;
- `sourceErrorCount`; and
- `sourceConflictCount`.

The parser should validate response shape strictly enough to avoid silently
rendering malformed data. Parser errors must be bounded strings through the
existing API error path. It must not retain or display raw response dumps,
headers, tokens, stack traces, source roots, payloads, request envelopes,
response envelopes, provider handler internals, plugin runtime modules, or
secret values.

## Shell Bridge

Add a fixed bridge client:

```text
shell/web/src/bridge/permissionPromptabilityClient.ts
```

The client should expose one function:

```ts
fetchPermissionPromptability(options: {
  authorityToken: string;
  apiBase?: string;
  signal?: AbortSignal;
})
```

It should call:

```text
/api/v1/permission-promptability/system-gate
```

with:

```http
Authorization: Bearer <authorityToken>
Accept: application/json
```

The client must not:

- use `postJson`;
- set `Idempotency-Key`;
- send a request body;
- build a query string;
- accept caller, capability, provider, payload, risk, actor, source-root, or
  prompt controls;
- read from `window.location.hash`;
- read or write browser storage; or
- duplicate promptability classification rules.

It may use the same small header-value validation pattern as the capability
invocation client.

## Shell Panel

Add a host panel:

```text
shell/web/src/host/PermissionPromptabilityPanel.tsx
```

The panel should accept the current `ShellAuthorityBootstrapState` from
`ShellRoot`, obtain the command authority token through the existing
`getCommandAuthorityToken()` helper, and fetch promptability only when command
authority is available.

The panel should render:

- a compact title, `Permission promptability`;
- a status badge:
  - `Promptable` when `promptability` is `promptable`;
  - `Not promptable` when `promptability` is `not_promptable`;
  - `No authority` before a command authority token exists;
  - `Failed` for fetch or parse errors;
- a short bounded summary from `promptabilityReason` or loading/error state;
- a manual `Refresh` button; and
- bounded diagnostic rows from the parsed response.

Recommended rows:

- `Promptability`;
- `Reason`;
- `Effective grant`;
- `Preflight`;
- `Preflight reason`;
- `Admission`;
- `Admission reason`;
- `Permission allowed`;
- `Permission reason`;
- `Caller active`;
- `Caller declares capability`;
- `Handler ready`;
- `Selected provider`;
- `Selected provider plugin`;
- `Selected capability`;
- `Selected risk`;
- `Requested provider`;
- `Missing facts`;
- `Database diagnostic`;
- `Grant diagnostic`;
- `Runtime diagnostics`;
- `Source diagnostics`; and
- `Diagnostic source`.

The panel should not display plugin source roots, raw payloads, raw events,
request/response envelopes, authority tokens, handoff fragments, stack traces,
or secret values.

## Shell Composition

Mount the panel from:

```text
shell/web/src/host/ShellRoot.tsx
```

near the existing permission-related panels:

```text
CapabilityInvocationDogfood
PermissionDecisionPanel
PermissionPromptabilityPanel
PermissionGrantAuditPanel
```

`ShellRoot` may pass the existing `authorityState` signal to the panel. It must
not contain the promptability route string, fetch function body, token parsing,
idempotency behavior, or permission mutation behavior.

## Authority Boundary

ADR-056 does not introduce new authority.

The panel may reuse the local shell command authority token because ADR-055's
HTTP read endpoint already requires that authority. The token remains an input
to the bridge client only; it must never be rendered, stored, logged, copied
into contract DTOs, or used to create new browser permission actions.

If no command authority is available, the panel should show a bounded
`No authority` state and avoid issuing the HTTP request.

## Read-Only And Non-Mutation Requirements

ADR-056 must not:

- grant permission;
- revoke permission;
- approve permission;
- prompt for permission;
- persist prompts;
- recover prompts;
- retry or replay denied requests;
- invoke provider handlers;
- reserve idempotency;
- create request envelopes;
- append capability invocation traces;
- append prompt events;
- append permission grant or revoke events;
- mutate plugin lifecycle state;
- activate plugins;
- mutate settings or secrets;
- create jobs, runs, branes, or relations;
- add HTTP endpoints;
- add backend services;
- add database migrations;
- add background polling;
- add source-root controls; or
- add generic promptability controls.

## Architecture Guards

Update architecture tests so ADR-056 is an allowed read boundary while prompt
and recovery behavior remain forbidden.

Guards should verify:

1. ADR-056 exists and is accepted.
2. The Web Shell references `/api/v1/permission-promptability/system-gate` only
   from `bridge/permissionPromptabilityClient.ts`.
3. The promptability bridge is fixed to `fetchJson`, `Authorization`, and the
   `authorityToken`, `apiBase`, and `signal` options only.
4. The promptability bridge does not use `postJson`, `Idempotency-Key`, request
   bodies, query parameters, caller/capability/provider/payload/risk/actor
   controls, browser storage, or handoff parsing.
5. The promptability contract contains only bounded ADR-055 response fields.
6. The promptability panel has no forms, inputs, selects, textareas,
   contenteditable elements, grant/revoke/approve/recovery/retry/replay
   strings, payload editors, provider selectors, source-root controls,
   browser storage, or authority token display.
7. `ShellRoot` only imports and mounts the panel and does not reference the
   promptability route, fetch function, authorization header, idempotency, or
   mutation symbols.
8. Existing guards continue to forbid HTTP prompt/recovery routes and Web Shell
   prompt/recovery controls.

## Testing Strategy

Use focused Web Shell tests and architecture guards:

1. Contract parser tests for a complete ADR-055 payload and malformed payload
   failure.
2. Bridge tests verifying the fixed route, authorization header, no query
   string, no body, and parsed response.
3. Panel tests for:
   - no-authority state;
   - promptable state;
   - not-promptable state;
   - loading state;
   - fetch failure;
   - manual refresh; and
   - absence of mutation controls.
4. Architecture tests for ADR acceptance, route allowlist, fixed bridge shape,
   bounded contract, and read-only panel behavior.
5. Full frontend typecheck and build.

Backend endpoint behavior is already covered by ADR-055 tests. ADR-056 should
not add backend behavior unless implementation uncovers a guard-only gap.

## Acceptance Criteria

ADR-056 is complete when:

1. The accepted ADR records the Web Shell read-only promptability boundary.
2. The Web Shell can display the ADR-055 fixed promptability diagnostic when
   local command authority is available.
3. The display never exposes user-selectable caller, capability, provider,
   payload, risk, actor, source-root, prompt, grant, revoke, approval,
   recovery, retry, replay, or idempotency controls.
4. Promptability remains diagnostic only and is not treated as authority.
5. No backend endpoint, app-service, data-layer, kernel, plugin, or migration
   changes are needed.
6. Architecture guards preserve the boundary.
7. Verification passes:

   ```sh
   .venv/bin/python -m unittest
   .venv/bin/python -m ruff check .
   .venv/bin/python -m ruff format --check .
   npm --prefix shell/web run typecheck
   npm --prefix shell/web run build
   git diff --check
   ```

## Open Questions

None. The chosen display is intentionally fixed and diagnostic-only.
