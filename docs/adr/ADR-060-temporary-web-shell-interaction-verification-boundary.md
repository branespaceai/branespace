# ADR-060: Temporary Web Shell Interaction Verification Boundary

Date: 2026-06-29

## Status

Proposed for written review

## Context

ADR-056 displayed the fixed system permission gate promptability diagnostic in
the current Web Shell as read-only status. ADR-059 added one temporary
authority-gated recovery control inside that same promptability panel.

The current `shell/web` source is a temporary local inspection and dogfood
surface. It is not the final branespace Web Shell architecture. It exists to
exercise narrow local node boundaries while the real shell remains out of
scope.

Static architecture guards now verify that the promptability panel references
only the fixed recovery bridge, hides generic controls, avoids retry and
replay, and refreshes promptability after recovery. TypeScript compilation and
the production build also pass. That is useful, but it does not prove the
rendered Solid component behaves correctly through actual state transitions.

The remaining risk is narrow:

```text
Does the temporary Web Shell actually hide, show, invoke, and refresh the
fixed recovery control when promptability and authority state change?
```

ADR-060 addresses that verification gap only.

## Options Considered

### Option A: Do Nothing

Keep the existing static architecture guards, typecheck, and build as the only
Web Shell verification.

This adds no moving parts, but it leaves the ADR-059 residual risk in place.
The project would still rely on source-shape assertions to infer rendered
component behavior.

### Option B: Add More Static Architecture Guards

Expand Python architecture guards around `PermissionPromptabilityPanel`.

This is rejected as the primary answer. More static assertions can protect
boundaries, but they still do not execute Solid rendering, event handlers, or
async refresh behavior.

### Option C: Add A Minimal DOM-Backed Component Interaction Harness

Add the smallest dev-only Web Shell test harness needed to render
`PermissionPromptabilityPanel`, mock its fixed browser bridges, click the fixed
recovery control, and assert the resulting promptability refresh behavior.

This is the proposed option. It verifies the only current browser interaction
gap without adding backend end-to-end tests, a running server, screenshots,
generic shell testing architecture, provider execution, or final Web Shell UX.

### Option D: Add Playwright Or Full Browser End-To-End Tests

Start the local server, serve the Web Shell, drive a browser, and verify the
recovery interaction through network requests.

This is rejected for this slice. It adds process orchestration, server
lifecycle, browser tooling, and broader fixture questions before the temporary
shell needs them. Those tools may become appropriate later, but they are too
large for the ADR-059 residual risk.

### Option E: Extract Pure UI Decision Helpers Only

Refactor promptability button visibility and recovery flow into pure functions
and test them with the existing Python or Node tooling.

This is insufficient. Pure helper tests can be useful, but ADR-060 is about
rendered interaction confidence. Extracting helpers would also risk changing
the component shape mainly for tests.

## Decision

Use Option C after this written design is approved.

Add a narrow, dev-only rendered interaction verification boundary for the
temporary Web Shell. The harness may add only the minimal Web Shell test runner
needed to render Solid components in a DOM-like environment and run a small
component interaction test.

The preferred shape is:

```text
shell/web/package.json
  scripts.test:interaction
  devDependencies.vitest
  devDependencies.jsdom

shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx
```

Use direct Solid rendering and ordinary DOM APIs. Do not add a UI testing
library unless a later implementation review proves that direct DOM testing is
less clear or less reliable.

The test harness is a verification boundary, not runtime architecture. It
must not create a shell test framework that leaks into production code.

## Verification Scope

ADR-060 should verify only rendered behavior for the fixed
`PermissionPromptabilityPanel` subject:

1. the recovery action is hidden when command authority is unavailable;
2. the recovery action is hidden when the current promptability snapshot is
   absent or `not_promptable`;
3. the recovery action is visible when command authority is available and the
   current fixed promptability snapshot is `promptable`;
4. clicking the recovery action calls the existing fixed recovery bridge
   exactly once with the command authority token;
5. clicking recovery refreshes promptability after the recovery attempt; and
6. the rendered component does not automatically retry, replay, or invoke the
   denied capability request.

The tests may mock:

- `fetchPermissionPromptability`;
- `recoverPermissionGate`; and
- `getCommandAuthorityToken`.

Mocks must use bounded synthetic contract objects only. They must not use real
authority tokens, app homes, plugin source roots, provider payloads, raw event
JSON, settings, or secrets.

## Forbidden Scope

ADR-060 must not add:

- Web Shell feature behavior;
- final Web Shell architecture;
- a new panel;
- prompt persistence;
- prompt ids;
- request ids;
- browser grant or revoke controls;
- generic permission management;
- generic promptability controls;
- provider selection;
- payload editing;
- capability invocation retry or replay;
- backend HTTP routes;
- app-service commands;
- kernel services;
- database migrations;
- runtime plugin loading changes;
- local server orchestration;
- screenshot testing;
- Playwright or browser end-to-end tests;
- Web Shell storage through `localStorage`, `sessionStorage`, IndexedDB, or
  cookies; or
- production runtime dependencies.

## Test Harness Boundaries

The Web Shell test harness may depend on Vite-native test execution because
the shell already uses Vite and Solid. It should remain under `shell/web` and
must not affect Python package boundaries.

The harness must not import from:

- `branespace.app`;
- `branespace.bootstrap`;
- `branespace.data_layer`;
- `branespace.surfaces`;
- `branespace.kernel`; or
- top-level `plugins`.

The component test must not reference raw HTTP route strings, request headers,
`Idempotency-Key`, `Content-Type`, request bodies, query strings, source
roots, provider payloads, retry controls, or replay controls. Those remain
guarded in the bridge and architecture tests.

## Architecture Guards

Architecture tests should verify:

1. ADR-060 exists and is accepted before implementation is completed.
2. Web Shell interaction tests are limited to the fixed temporary
   promptability/recovery component boundary.
3. The Web Shell test harness does not introduce Playwright, Cypress,
   screenshot tests, browser end-to-end server orchestration, React testing
   dependencies, backend imports, plugin imports, or runtime dependencies.
4. Interaction tests mock the fixed promptability and recovery bridges instead
   of contacting local HTTP.
5. Interaction tests do not contain `Idempotency-Key`, `Content-Type`, request
   bodies, query strings, provider payloads, retry, replay, grant controls,
   revoke controls, `localStorage`, `sessionStorage`, IndexedDB, cookies, or
   shell authority handoff fragments.
6. The interaction test asserts hidden behavior for non-promptable state.
7. The interaction test asserts visible behavior for promptable state.
8. The interaction test asserts one recovery call followed by a promptability
   refresh.

## Consequences

The temporary Web Shell gains one narrow rendered interaction verification
boundary. This improves confidence in ADR-059 without adding browser mutation
scope, final shell UX, backend routes, kernel behavior, plugin behavior, or
provider routing.

The main cost is one dev-only JavaScript test runner and DOM environment
inside `shell/web`. That cost is acceptable only because it closes a specific
rendered interaction gap and remains replaceable when the real Web Shell
arrives.

Future ADRs may add broader browser tests, full end-to-end tests, final shell
permission UX, prompt persistence, or richer interaction coverage only after
their own design boundaries.
