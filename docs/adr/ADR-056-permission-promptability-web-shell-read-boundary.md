# ADR-056: Permission Promptability Web Shell Read Boundary

Date: 2026-06-28

## Status

Accepted

## Context

ADR-053 defined permission prompt and recovery vocabulary without adding prompt
behavior, persistence, HTTP prompt routes, Web Shell controls, recovery, or
mutation.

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
endpoint:

```http
GET /api/v1/permission-promptability/system-gate
Authorization: Bearer <local shell command authority token>
```

The Web Shell already displays adjacent diagnostics: local node status, the
fixed capability probe and local HTTP preflight metadata, the fixed permission
decision for the permission gate dogfood path, and the permission grant audit.
It still does not display promptability.

The next smallest step is to display the ADR-055 fixed promptability diagnostic
in the Web Shell as read-only status. This follows the recent cadence:
transport-neutral app-service and CLI first, local HTTP read boundary second,
and Web Shell read display third.

This boundary remains separate from permission prompts, prompt lifecycle
persistence, recovery commands, grant/revoke mutation, provider routing
expansion, capability invocation, settings, secrets, background workers,
marketplace trust, cloud sync, and broader frontend permission UX.

## Options Considered

### Option A: Keep Promptability Out Of The Web Shell

Leave promptability visible only through the app-service query, trusted CLI,
and local HTTP endpoint.

This is the lowest-change path, but it leaves the newly accepted local HTTP
read contract invisible in the shell and forces developers to correlate
permission decision, preflight, and grant audit displays by hand.

### Option B: Add Fixed Read-Only Promptability Panel

Add a compact Web Shell panel that calls ADR-055 for the fixed system gate
subject and renders bounded promptability metadata.

This is the chosen option. It makes the accepted promptability diagnostic
visible without introducing browser permission mutation, prompts, recovery,
generic inspection, source-root controls, provider selectors, replay, or
idempotency behavior.

### Option C: Fold Promptability Into The Permission Decision Panel

Fetch promptability inside the existing permission decision panel and display
it as another row or section.

This is rejected for now. Permission decision inspection and promptability
inspection have different HTTP contracts and authority requirements. The
permission decision route is a plain read. ADR-055's promptability route
requires local command authority. Keeping the panels separate preserves those
boundaries.

### Option D: Add Web Shell Prompt Or Recovery Controls

Let a promptable result start a grant, approval, recovery, retry, replay, or
prompt-persistence flow.

This is rejected. Promptability is diagnostic, not authority. Recovery and
browser permission mutation require separate user-intent, audit,
confusion-resistance, replay, and authorization designs.

### Option E: Add Generic Promptability Inspector

Let the browser choose caller plugin id, capability name, provider id, source
surface, risk class, payload, actor, or source roots.

This is rejected. ADR-054 and ADR-055 intentionally fixed the subject. A
generic inspector would expand provider routing, payload privacy, source-root,
and permission-management surface area before the fixed dogfood path has fully
settled.

## Decision

Use Option B.

Add a read-only Web Shell panel over:

```http
GET /api/v1/permission-promptability/system-gate
Authorization: Bearer <local shell command authority token>
```

The Web Shell display is a read-only projection of ADR-055. It does not
classify promptability locally and does not infer authority from the displayed
result.

This boundary is intentionally narrow: no grant/revoke mutation, no recovery,
no retry/replay, no idempotency, no source-root controls, and no generic
promptability.

## Shell Read Contract

The Web Shell may add:

```text
shell/web/src/contracts/permissionPromptability.ts
shell/web/src/bridge/permissionPromptabilityClient.ts
shell/web/src/host/PermissionPromptabilityPanel.tsx
```

The browser-side contract parser should expose only the ADR-055 response
fields:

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
rendering malformed data. It must not retain raw response dumps, headers,
tokens, stack traces, source roots, payloads, request envelopes, response
envelopes, provider handler internals, plugin runtime modules, or secret
values.

## Shell Bridge

The bridge may call only the fixed ADR-055 route:

```text
/api/v1/permission-promptability/system-gate
```

The bridge must require an existing local shell command authority token and set
only:

```http
Authorization: Bearer <authorityToken>
Accept: application/json
```

The bridge must not attach:

- `Idempotency-Key`;
- request bodies;
- query strings;
- mutation methods;
- caller, capability, provider, payload, risk, actor, source-root, prompt id,
  request-envelope, or response-envelope controls;
- shell handoff codes;
- browser storage values; or
- locally computed promptability decisions.

The bridge may use the same small header-value validation pattern as the
capability invocation client.

## UI Boundary

`ShellRoot` may render a compact `PermissionPromptabilityPanel` near the
existing permission-related diagnostics:

```text
CapabilityInvocationDogfood
PermissionDecisionPanel
PermissionPromptabilityPanel
PermissionGrantAuditPanel
```

The panel may show:

- loading state;
- no-authority state;
- unavailable HTTP surface or network error;
- malformed response error;
- `promptable` or `not_promptable`;
- `promptability_reason`;
- effective grant state;
- preflight state and reason;
- admission state and reason;
- permission allowed state and reason;
- caller active state;
- caller declared capability state;
- handler readiness;
- selected provider metadata;
- requested provider state;
- missing subject facts;
- database and grant diagnostics;
- runtime and source diagnostic counts;
- diagnostic source; and
- a manual `Refresh` button.

The panel must not show raw permission grant rows, raw event payloads, raw
provider payloads or responses, command authority tokens, idempotency keys,
request headers, plugin source roots, source paths, runtime module names,
handler names, tracebacks, stack traces, handoff fragments, browser storage
values, or secret values.

The panel must not include grant buttons, revoke buttons, prompt controls,
approve controls, recovery controls, retry or replay controls, provider
selectors, caller/capability inputs, source-root inputs, risk-class inputs,
JSON editors, settings forms, command history, background polling, automatic
retries, or plugin-provided frontend surfaces.

## Error Handling

The panel should distinguish:

- command authority unavailable;
- request in flight;
- network or unavailable HTTP node;
- non-OK HTTP response;
- malformed response shape;
- missing database diagnostic;
- grant-read diagnostic unavailability;
- runtime lifecycle or activation diagnostic; and
- promptable or not-promptable diagnostic states.

All displayed errors should be bounded, human-readable strings. Manual refresh
may re-read the endpoint. Refresh must not carry idempotency, mutation intent,
provider selection, source-root controls, or prompt/recovery controls.

## Package Boundaries

- `shell/web/src/contracts` owns browser-side TypeScript response contracts and
  parsing.
- `shell/web/src/bridge` owns the fixed read-only HTTP client call.
- `shell/web/src/host` owns the visible panel and shell composition.
- `shell/web/src/styles` may receive small additions following existing panel
  and row patterns.
- Python backend packages should not change except for architecture tests unless
  implementation discovers a test-only gap in the accepted ADR-055 contract.
- `kernel`, `data_layer`, `app/services`, `app/server`, and `surfaces/http`
  should not change for this ADR.
- top-level `plugins/` remains a source catalog and is not imported by the Web
  Shell or Python source.

## Architecture Guards

Add or update architecture tests to verify:

1. ADR-056 exists and is accepted.
2. The Web Shell references `/api/v1/permission-promptability/system-gate` only
   from the promptability bridge client.
3. The promptability bridge uses `fetchJson`, requires `authorityToken`, and
   exposes only `authorityToken`, `apiBase`, and `signal` options.
4. The promptability bridge does not use `postJson`, `Idempotency-Key`,
   request bodies, query strings, caller/capability/provider/payload/risk/actor
   controls, source-root controls, browser storage, or handoff parsing.
5. The promptability contract contains only bounded ADR-055 response fields and
   no raw payloads, headers, tokens, tracebacks, source roots, request
   envelopes, response envelopes, runtime module names, or handler internals.
6. The promptability panel has no forms, inputs, selects, textareas,
   contenteditable elements, grant/revoke/approve/recovery/retry/replay
   controls, payload editors, provider selectors, source-root controls,
   browser storage, authority token display, or handoff parsing.
7. `ShellRoot` only imports and mounts the promptability panel and does not
   reference the promptability route, fetch function body, authorization
   header, idempotency, prompt/recovery, or mutation symbols.
8. Existing guards continue to forbid HTTP prompt/recovery routes and Web Shell
   prompt/recovery controls.

## Consequences

The Web Shell gains visibility into the fixed permission promptability
diagnostic without becoming a permission prompt or recovery surface.

Promptability remains a conservative read projection. A `promptable` display
does not authorize a grant, approval, retry, replay, or prompt creation.

Future ADRs may design browser prompt presentation, recovery commands, or
permission mutation. Those designs must explicitly handle user intent,
authority, audit, confusion resistance, prompt lifecycle persistence, and
replay semantics.
