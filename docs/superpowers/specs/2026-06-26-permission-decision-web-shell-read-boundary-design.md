# Permission Decision Web Shell Read Boundary Design

Date: 2026-06-26

## Context

ADR-027 introduced transport-neutral permission decision inspection for the
question:

```text
Would this active caller currently be allowed to request this active capability?
```

ADR-050 exposed that smaller permission broker diagnostic through a read-only
local HTTP endpoint:

```http
GET /api/v1/permission-decisions/inspect
```

The endpoint accepts `caller_plugin_id` and `capability_name`, uses
server-configured plugin source roots, and must not invoke providers, mutate
permission grants, reserve idempotency, append events, create request
envelopes, or accept request-controlled source roots or provider selection.

The Web Shell already dogfoods adjacent read boundaries:

- local node status;
- the first capability invocation dogfood control;
- read-only permission grant audit display from ADR-049.

The next narrow step is to dogfood ADR-050 with a compact read-only Web Shell
diagnostic panel. This should make the current permission decision for the
repo-local permission-gated dogfood path visible without turning the browser
into a permission management surface.

## Goals

1. Add a small Web Shell read-only diagnostic over the ADR-050 HTTP endpoint.
2. Display the current permission decision for the first-party permission gate
   probe caller and capability:

   ```text
   caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
   capability_name: system.permission_gate_probe.observe
   ```

3. Show enough bounded metadata to explain the decision:
   availability, allowed/denied state, reason, provider status/count, provider
   id, provider plugin id, risk class, caller active state, caller requirement
   declaration, database/runtime/source diagnostics, and app home.
4. Follow the existing Web Shell pattern:
   `contracts` parser, `bridge` client, `host` panel, and `ShellRoot`
   composition.
5. Preserve ADR-050's security boundary: read-only, no command authority, no
   idempotency, no grant/revoke mutation, no provider invocation, no source-root
   controls, and no provider selector.
6. Add architecture guards that allow this one read-only Web Shell reference
   while continuing to forbid permission grant/revoke controls and HTTP
   mutation.

## Non-Goals

This design does not add:

- Web Shell grant controls;
- Web Shell revoke controls;
- permission prompt UX;
- permission approval or recovery flows;
- HTTP permission mutation;
- command authority changes;
- idempotency changes;
- provider routing, provider selection, or invocation;
- source-root controls;
- plugin lifecycle controls;
- settings or secrets UI;
- background polling;
- automatic refresh;
- caller/capability free-form inputs;
- generic permission explorer;
- generic event browser;
- raw event payload display;
- persistent browser storage;
- backend endpoint changes;
- database migrations;
- kernel changes; or
- plugin-provided frontend surfaces.

## Options Considered

### Option A: Keep Permission Decision Inspection Outside The Web Shell

Do not add browser visibility. Developers can use the ADR-027 CLI command or
the ADR-050 HTTP endpoint directly.

This keeps the shell unchanged, but it leaves a newly accepted local HTTP read
contract undogfooded and makes the first permission-gated path harder to reason
about from the local shell.

### Option B: Add A Fixed Read-Only Permission Decision Panel

Add a compact Web Shell panel that queries ADR-050 for the first-party
permission gate probe caller/capability tuple and displays bounded decision
metadata.

This dogfoods the exact permission-gated path introduced by ADR-045 and the
HTTP read boundary introduced by ADR-050. It is small, explicit, and avoids a
browser permission management UX.

### Option C: Add A Filterable Permission Decision Inspector

Let the browser choose caller plugin id and capability name.

This is useful later, but it is too much UX surface for the first browser
permission decision boundary. Free-form inputs also invite source/provider
selection pressure, confusion with grant mutation, and broader permission
management before the user-intent model exists.

### Option D: Add Permission Prompts Or Grant/Revoke Controls

Display the decision and let the user grant, revoke, or approve from the same
panel.

This is rejected. Browser permission mutation requires a separate authority,
user-intent, CSRF/confusion, audit, recovery, and trust-presentation design.
Read visibility must not quietly become permission management.

## Recommended Approach

Use Option B.

Add a fixed, read-only Web Shell panel over:

```http
GET /api/v1/permission-decisions/inspect?caller_plugin_id=ai.branespace.system.permission_gate_probe_caller&capability_name=system.permission_gate_probe.observe
```

The panel is a diagnostic display for the first permission-gated dogfood path.
It may manually refresh the current bounded snapshot. It must not accept user
input for caller, capability, provider, source root, risk class, grant, revoke,
or prompt behavior.

## Shell Read Contract

Add a browser-side contract module:

```text
shell/web/src/contracts/permissionDecision.ts
```

It should parse the ADR-050 response shape into camelCase TypeScript values:

- `appHome`;
- `databaseError`;
- `runtimeLifecycleError`;
- `runtimeActivationError`;
- `runtimeFailedImportCount`;
- `runtimeFailedEntrypointCount`;
- `runtimeFailedProviderValidationCount`;
- `sourceErrorCount`;
- `sourceConflictCount`;
- `callerPluginId`;
- `capabilityName`;
- `decisionAvailable`;
- `allowed`;
- `reason`;
- `providerStatus`;
- `providerCount`;
- `providerId`;
- `providerPluginId`;
- `riskClass`;
- `callerActive`;
- `callerDeclaresCapability`.

The parser should validate response shape strictly enough to avoid silently
rendering malformed data. Parser errors must be bounded strings. It must not
retain or display raw response dumps, headers, tokens, stack traces, source
paths, provider payloads, or plugin internals.

## Shell Bridge

Add a read-only bridge client:

```text
shell/web/src/bridge/permissionDecisionClient.ts
```

The bridge may call only:

```http
GET /api/v1/permission-decisions/inspect?caller_plugin_id=ai.branespace.system.permission_gate_probe_caller&capability_name=system.permission_gate_probe.observe
Accept: application/json
```

The bridge must not attach:

- `Authorization`;
- `Idempotency-Key`;
- command authority tokens;
- shell handoff codes;
- request bodies;
- mutation methods;
- plugin source root query parameters;
- source root query parameters;
- provider id query parameters; or
- caller/capability values from free-form UI input.

The client should use the existing `fetchJson` helper.

## UI Boundary

Add a compact panel such as:

```text
shell/web/src/host/PermissionDecisionPanel.tsx
```

`ShellRoot` may render the panel near the existing capability invocation
dogfood and permission audit panels.

The panel may show:

- loading state;
- unavailable HTTP surface or network error;
- malformed response error;
- missing database diagnostic;
- runtime/source diagnostic counts;
- whether the decision is available;
- allowed/denied/unavailable decision state;
- reason;
- caller plugin id;
- capability name;
- caller active state;
- whether the caller declares the capability;
- provider status;
- provider count;
- provider id;
- provider plugin id;
- risk class;
- app home; and
- a manual `Refresh` button.

The panel must not show:

- raw permission grant rows;
- raw event payloads;
- raw provider payloads or responses;
- command authority tokens;
- idempotency keys;
- request headers;
- plugin source roots;
- source paths;
- runtime module names;
- handler names;
- tracebacks;
- stack traces; or
- secret values.

The panel must not include:

- grant buttons;
- revoke buttons;
- prompt/approve controls;
- provider selectors;
- caller/capability inputs;
- source-root inputs;
- risk-class inputs;
- JSON editors;
- settings forms;
- command history;
- replay controls;
- background polling;
- automatic retries; or
- plugin-provided frontend surfaces.

## Error Handling

The panel should distinguish:

- request in flight;
- network or unavailable HTTP node;
- non-OK HTTP response;
- malformed response shape;
- missing database diagnostic;
- runtime lifecycle or activation diagnostic;
- unavailable decision; and
- allowed or denied decision.

All displayed errors should be bounded, human-readable strings. Manual refresh
may re-read the endpoint. Refresh must not carry command authority,
idempotency, mutation intent, provider selection, or source-root controls.

## Package Boundaries

- `shell/web/src/contracts` owns browser-side TypeScript response contracts and
  parsing.
- `shell/web/src/bridge` owns the read-only HTTP client call.
- `shell/web/src/host` owns the visible panel and shell composition.
- `shell/web/src/styles` may receive small additions following existing panel
  and row patterns.
- Python backend packages should not change except for architecture tests unless
  implementation discovers a test-only gap in the accepted ADR-050 contract.
- `kernel`, `data_layer`, `app/services`, `app/server`, and `surfaces/http`
  should not change for this ADR.
- top-level `plugins/` remains a source catalog and is not imported by the Web
  Shell or Python source.

## Architecture Guards

Architecture tests should replace or narrow the existing ADR-050 guard that
forbids all Web Shell permission decision references. The new guard should
allow only the dedicated read-only panel, contract, and bridge while continuing
to forbid permission management and mutation.

Tests should guard that:

1. Web Shell source may reference `/api/v1/permission-decisions/inspect` only
   from the dedicated permission decision bridge/client path.
2. Web Shell source does not call `POST`, `PUT`, `PATCH`, or `DELETE` for
   permission decision or permission grant lifecycle routes.
3. Web Shell source does not reference grant/revoke command routes,
   `permission-grants grant`, `permission-grants revoke`, or equivalent
   mutation labels.
4. Web Shell permission decision code does not reference `Authorization`,
   `Idempotency-Key`, command authority token accessors, shell handoff codes, or
   idempotency key generators.
5. Web Shell permission decision code does not reference `plugin_source_root`,
   `plugin_source_roots`, `source_root`, or `source_roots`.
6. Web Shell permission decision code does not send or render `provider_id` as
   a request control.
7. Web Shell permission decision code does not use `localStorage`,
   `sessionStorage`, `indexedDB`, `document.cookie`, or URL-token storage.
8. Web Shell permission decision UI does not expose grant, revoke, approve,
   prompt, provider, lifecycle, settings, JSON payload, command history, replay,
   source-root, caller, capability, or risk-class controls.
9. Existing HTTP route guards still forbid HTTP grant/revoke mutation.
10. Existing top-level `plugins/` import guards remain intact.

## Verification

The implementation should run at least:

```sh
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Before merge, broader verification should include:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Because `shell/web` currently has no dedicated JavaScript test runner, this ADR
does not require adding one. Parser and client confidence should come from
strict TypeScript parsing code, architecture guards, and browser/manual smoke
testing. A TypeScript test harness can be designed later if shell logic grows
materially.

Manual smoke testing should start the local HTTP node and Web Shell, then
confirm that the panel can show:

- denied high-risk permission decision before a CLI grant;
- allowed high-risk permission decision after a CLI grant;
- denied high-risk permission decision again after CLI revoke;
- missing database diagnostic when pointed at a fresh home; and
- bounded malformed-response handling if a test fixture or manual interception
  supplies invalid response data.

## Acceptance Criteria

1. The Web Shell displays a read-only permission decision panel backed by
   ADR-050.
2. The panel queries only the fixed permission-gate probe caller/capability
   tuple.
3. The panel displays allowed, denied, and unavailable decision states with
   bounded metadata.
4. The panel has a manual refresh action that only re-reads the ADR-050
   endpoint.
5. The Web Shell decision client does not attach `Authorization`,
   `Idempotency-Key`, command authority tokens, handoff codes, request bodies,
   source roots, plugin source roots, provider ids, or mutation methods.
6. The Web Shell does not add grant, revoke, prompt, provider, lifecycle,
   settings, JSON payload, command history, replay, source-root, caller,
   capability, or risk-class controls.
7. Backend Python packages do not change except for architecture tests unless
   implementation discovers a test-only gap in ADR-050.
8. Architecture tests allow the read-only Web Shell decision display and
   continue to forbid Web Shell permission grant/revoke controls and HTTP
   grant/revoke mutation.
9. `npm --prefix shell/web run typecheck`, `npm --prefix shell/web run build`,
   and `tests.test_architecture` pass.

## Follow-Up Work

Likely follow-up ADRs:

- Web Shell permission decision filters after a dedicated permission UX design;
- permission prompt and recovery model;
- Web Shell grant/revoke UX only after dedicated authority, user-intent,
  confusion-resistance, and audit designs;
- read-only route-aware admission/preflight diagnostics in the Web Shell;
- TypeScript test harness for shell parser/client behavior if shell logic grows;
- durable permission decision projection tables only if direct service reads
  become insufficient.
