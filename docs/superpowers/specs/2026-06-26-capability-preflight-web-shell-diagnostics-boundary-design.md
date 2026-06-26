# Capability Preflight Web Shell Diagnostics Boundary Design

Date: 2026-06-26

## Context

ADR-043 added the first narrow Web Shell capability invocation dogfood control.
That control invokes one fixed local capability through the existing local HTTP
command route.

ADR-044 then added an authenticated local HTTP preflight endpoint for the same
fixed command subject:

```http
GET /api/v1/capability-invocations/local-http-preflight
```

The endpoint is read-only. It accepts the existing local shell command
authority, computes the local HTTP command preflight for the fixed system
provider probe, and returns bounded metadata such as command admission,
selected provider metadata, selected risk class, and handler readiness. It
must not reserve idempotency, append events, create request envelopes, invoke
providers, mutate grants, initialize missing homes, or expose raw payloads.

ADR-045 through ADR-051 made the permission-gated dogfood path and adjacent
permission audit/decision read surfaces visible. After ADR-051, the Web Shell
can show the permission decision for the fixed permission-gated path, but the
existing `Capability probe` panel still shows only:

- `Readiness`; and
- `Readiness reason`.

The next small step is to make the already available route-aware preflight
diagnostics visible in the existing dogfood panel without creating a broader
browser command, routing, provider, or permission management surface.

## Goals

1. Enrich the existing Web Shell `Capability probe` panel with bounded
   read-only local HTTP preflight diagnostics from ADR-044.
2. Keep the diagnostics attached to the fixed probe flow instead of creating a
   separate generalized preflight inspector.
3. Display enough preflight metadata to explain why the fixed invoke button is
   ready, denied, unavailable, or handler-missing.
4. Preserve the existing local shell authority and invoke behavior. The panel
   may use authority only through the existing ADR-044 preflight client and the
   existing ADR-043 invocation flow.
5. Preserve the existing fixed caller/capability/provider behavior in the
   browser client.
6. Add architecture guards that allow the read-only diagnostics display and
   continue to forbid Web Shell mutation, provider routing expansion, source
   controls, replay, storage, and permission grant/revoke UX.

## Non-Goals

This design does not add:

- a new HTTP endpoint;
- backend service changes unless implementation discovers a test-only
  architecture guard gap;
- new command authority behavior;
- idempotency behavior changes;
- grant controls;
- revoke controls;
- permission prompt UX;
- approve or recovery flows;
- provider selectors;
- caller or capability inputs;
- requested provider id inputs;
- source-root or plugin-source-root controls;
- payload editors;
- JSON editors;
- command history;
- response replay;
- browser persistence;
- background polling;
- automatic refresh loops;
- generic preflight inspection;
- generic admission inspection;
- plugin lifecycle controls;
- settings or secrets UI;
- kernel changes;
- database migrations; or
- plugin-provided frontend surfaces.

## Options Considered

### Option A: Keep The Existing Two-Row Preflight Display

Keep showing only readiness state and reason in the `Capability probe` panel.

This avoids any Web Shell change, but it leaves already accepted ADR-044
diagnostics hidden. When the fixed invoke button is disabled, the user can see
that the preflight is not ready but not which bounded admission, routing,
permission, provider, or handler state caused it.

### Option B: Enrich The Existing Capability Probe Panel

Keep one `Capability probe` panel and expand its preflight result from two rows
to the bounded ADR-044 diagnostic fields already parsed by the Web Shell
contract.

This keeps the diagnostic next to the action it gates. It is small, explicit,
and continues the fixed dogfood pattern. It avoids another standalone browser
surface and does not change authority, mutation, routing, or provider behavior.

### Option C: Add A Separate Preflight Diagnostics Panel

Add a new panel dedicated to local HTTP preflight diagnostics.

This makes the diagnostic concept more visible, but it creates another Web
Shell surface for the same fixed dogfood path. At this stage the additional
panel would duplicate context from `Capability probe` and increase pressure to
make the diagnostic filterable before the broader permission UX exists.

### Option D: Add A Generic Filterable Preflight Inspector

Let the browser choose caller, capability, provider, route, command origin, or
payload and inspect arbitrary preflight outcomes.

This is rejected. A filterable inspector is a broader debugging tool and would
invite provider routing, caller/capability input, source root, and payload
surface area before those boundaries have a dedicated design.

## Recommended Approach

Use Option B.

Enrich the existing `Capability probe` panel in:

```text
shell/web/src/host/CapabilityInvocationDogfood.tsx
```

The enriched panel continues to call:

```text
preflightSystemProviderProbe(...)
invokeSystemProviderProbe(...)
```

from the existing bridge client. It does not add new client functions or change
the fixed endpoint tuple. It renders more of the existing
`CapabilityInvocationPreflightResponse` after a successful preflight read.

## Displayed Preflight Fields

The panel should display bounded rows for the fixed local HTTP preflight
snapshot:

- `Readiness` from `preflightState`;
- `Readiness reason` from `preflightReason`;
- `Command origin` from `commandOrigin`;
- `Command allowed` from `commandAllowed`;
- `Command reason` from `commandReason`;
- `Caller` from `callerPluginId`;
- `Capability` from `capabilityName`;
- `Requested provider` from `requestedProviderId`, rendered as `none` when
  absent;
- `Selected provider` from `selectedProviderId`, rendered as `none` when
  absent;
- `Selected provider plugin` from `selectedProviderPluginId`, rendered as
  `none` when absent;
- `Selected capability` from `selectedCapabilityName`, rendered as `none` when
  absent;
- `Selected risk` from `selectedRiskClass`, rendered as `none` when absent;
  and
- `Handler ready` from `handlerReady`, rendered as `yes`, `no`, or `unknown`.

The display may keep the existing compact status badge and invoke button
behavior. It must not add data entry fields or repair actions.

## Authority Boundary

ADR-052 does not change authority.

The panel may continue to obtain the command authority token from the existing
shell authority module because ADR-044 already requires local command authority
for the local HTTP preflight subject. The enriched display must not:

- persist the authority token;
- show the authority token;
- mint or redeem authority;
- attach authority anywhere except the existing local HTTP preflight/invocation
  client paths;
- add authority scope display;
- introduce a new handoff path; or
- make preflight diagnostics available for request-selected subjects.

## Read-Only Boundary

The enriched display is read-only. It must not:

- grant permissions;
- revoke permissions;
- prompt for permission;
- approve a denied request;
- call permission grant or revoke HTTP routes;
- reserve idempotency during preflight;
- create a request envelope during preflight;
- append events during preflight;
- append trace events during preflight;
- invoke provider handlers during preflight;
- mutate plugin lifecycle state;
- mutate settings or secrets;
- store diagnostics in browser storage; or
- retry or replay failed commands.

The only mutation still reachable from the panel is the existing ADR-043
explicit `Invoke` button, which remains gated by local command authority,
preflight readiness, and bounded idempotency. ADR-052 does not change that
command path.

## Shell Contract And Bridge Impact

The existing contract already parses the required ADR-044 preflight fields in:

```text
shell/web/src/contracts/capabilityInvocation.ts
```

The existing bridge already calls the fixed local HTTP preflight route in:

```text
shell/web/src/bridge/capabilityInvocationClient.ts
```

ADR-052 should not add new HTTP routes, new bridge endpoints, new request
parameters, or new response fields unless implementation proves that the
existing contract is missing a field already present in the accepted ADR-044
response shape.

If a parser guard is adjusted, the change must stay bounded to the existing
preflight response shape and must not retain raw payloads, headers, tracebacks,
tokens, source paths, provider payloads, permission grant rows, or event
payloads.

## Architecture Guards

Architecture tests should make the boundary explicit:

1. The Web Shell may display the existing local HTTP preflight fields in
   `CapabilityInvocationDogfood.tsx`.
2. The Web Shell must not add provider selectors, caller/capability inputs,
   requested provider id inputs, source-root controls, payload editors, JSON
   editors, command history, replay controls, browser storage, background
   queues, grant controls, revoke controls, prompt controls, or approve
   controls.
3. The Web Shell preflight client remains fixed to the existing system provider
   probe path and must not accept request-selected provider, caller,
   capability, command origin, source root, plugin source root, or payload
   values from UI state.
4. The Web Shell does not add HTTP grant or revoke mutation.
5. The Web Shell does not add new HTTP preflight routes or general-purpose
   preflight inspector files.
6. Backend Python implementation files remain unchanged unless an
   architecture-test-only gap is discovered.

The guards may live alongside the existing Web Shell capability invocation,
permission audit, and permission decision guard tests.

## Testing

Focused implementation verification should include:

```bash
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

If architecture tests are changed:

```bash
.venv/bin/python -m ruff check tests/test_architecture.py
.venv/bin/python -m ruff format --check tests/test_architecture.py
```

Before branch completion, run the standard full verification:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

The existing `httpx2/_models.py:397` deprecation warning may appear during
HTTP tests and is not a failure.

## Acceptance Criteria

1. The existing `Capability probe` panel displays bounded local HTTP preflight
   diagnostics beyond readiness and reason.
2. The enriched display uses only the existing fixed
   `preflightSystemProviderProbe` client path.
3. The panel keeps the existing invoke behavior and does not change command
   authority or idempotency behavior.
4. The panel displays absent nullable preflight values as bounded placeholders,
   not raw payloads.
5. No new HTTP endpoint, backend service, database migration, kernel primitive,
   plugin runtime behavior, or plugin-provided frontend surface is added.
6. No grant, revoke, prompt, approve, provider selector, caller/capability
   input, requested-provider input, source-root control, payload editor, JSON
   editor, command history, replay, browser storage, or background queue is
   added.
7. Architecture tests guard the ADR-052 read-only boundary and continue to
   guard against Web Shell permission mutation and provider/source-root
   expansion.
8. `tests.test_architecture`, Web Shell typecheck, and Web Shell build pass.

## Follow-Up Work

Likely follow-up ADRs:

- permission prompt and recovery model;
- Web Shell grant/revoke UX only after dedicated authority, user-intent,
  confusion-resistance, and audit designs;
- route-aware diagnostics for more subjects only after a generic inspector
  design;
- TypeScript test harness for shell parser/client behavior if shell logic
  grows materially; and
- durable preflight/admission diagnostic projections only if direct service
  reads become insufficient.
