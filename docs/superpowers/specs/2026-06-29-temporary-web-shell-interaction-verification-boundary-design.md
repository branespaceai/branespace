# Temporary Web Shell Interaction Verification Boundary Design

Date: 2026-06-29

## Status

Approved for implementation. ADR-060 is accepted.

## Target ADR

ADR-060: Temporary Web Shell Interaction Verification Boundary

## Goal

Add the smallest rendered Web Shell interaction verification boundary needed
to prove the ADR-059 temporary recovery control behaves correctly as a Solid
component.

The design answers one narrow question:

```text
Does the rendered temporary promptability panel hide, show, invoke, and refresh
the fixed recovery control only under the ADR-059 conditions?
```

It must not add final Web Shell architecture, backend end-to-end testing,
browser automation, new product UX, prompt persistence, generic permission
controls, retry or replay, provider routing, runtime plugin behavior, kernel
behavior, or database changes.

## Current State

ADR-056 exposed the fixed system permission gate promptability diagnostic in
the current Web Shell.

ADR-059 added one authority-gated recovery action inside
`PermissionPromptabilityPanel`. The action:

- appears only when command authority is available;
- requires the current promptability snapshot to be `promptable`;
- calls `recoverPermissionGate`;
- uses the existing fixed Web Shell recovery bridge;
- refreshes promptability after the recovery attempt; and
- does not retry or replay the denied capability invocation.

The repository currently verifies that behavior through:

- Python architecture guards;
- TypeScript typecheck; and
- Web Shell production build.

The Web Shell package has no test runner today. Its scripts are:

```json
{
  "dev": "vite --host 127.0.0.1",
  "build": "tsc --noEmit && vite build",
  "typecheck": "tsc --noEmit"
}
```

Static guards are valuable but incomplete. They can assert that source files
contain or avoid specific symbols, but they do not render Solid components,
drive click handlers, observe asynchronous state transitions, or prove that
promptability refresh occurs after recovery.

The current `shell/web` is a temporary dogfood and inspection shell. It is not
the final branespace Web Shell architecture. Any verification added now must
remain narrow, dev-only, and easy to replace.

## Recommendation

Use Option C:

```text
Add a minimal DOM-backed Solid component interaction test harness scoped to
PermissionPromptabilityPanel.
```

Use the existing Vite and Solid toolchain. Add only a dev-only test runner and
DOM environment for Web Shell component tests:

- `vitest`;
- `jsdom`; and
- one `test:interaction` script.

Prefer direct Solid rendering plus ordinary DOM APIs. Do not add
`@testing-library/*` in this slice unless implementation review proves direct
DOM testing makes the tests unclear or brittle.

## Options Considered

### Option A: Do Nothing

Keep relying on architecture guards, typecheck, and build.

This has the fewest moving parts, but it preserves the known ADR-059 residual
risk. It does not execute the rendered component path.

### Option B: Add More Static Guards

Add stronger architecture assertions around source text in
`PermissionPromptabilityPanel`.

This can reduce accidental broadening, but it cannot verify rendered state,
click behavior, async recovery flow, or post-recovery refresh.

### Option C: Add A Minimal DOM-Backed Component Interaction Harness

Add a small Vitest/jsdom harness under `shell/web` and one interaction test
for `PermissionPromptabilityPanel`.

This is recommended. It is the smallest practical rendered verification
boundary for the existing Solid component while avoiding a real backend,
browser orchestration, screenshots, final shell architecture, and broad test
framework expansion.

### Option D: Add Playwright Or Full Browser End-To-End Tests

Run the local node, serve the shell, and drive the UI in a real browser.

This is rejected for ADR-060. It adds server lifecycle, browser lifecycle,
network fixtures, timing concerns, and larger maintenance burden before the
temporary shell needs that level of coverage.

### Option E: Extract Pure Helper Functions And Test Those

Refactor visibility and recovery conditions into pure functions.

This is rejected as the primary verification. Pure helpers do not verify the
rendered component, event handler wiring, or async refresh behavior. Refactors
made mainly to support tests would also risk changing production code shape
for a temporary surface.

## Proposed Files

Add or modify only:

```text
docs/adr/ADR-060-temporary-web-shell-interaction-verification-boundary.md
docs/superpowers/specs/2026-06-29-temporary-web-shell-interaction-verification-boundary-design.md
shell/web/package.json
shell/web/package-lock.json
shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx
tests/test_architecture.py
```

The written spec has been reviewed and approved. Implementation may proceed
through the task plan, without broadening beyond the files listed here.

## Test Harness Contract

The Web Shell package may add:

```json
{
  "scripts": {
    "test:interaction": "vitest run --environment jsdom"
  },
  "devDependencies": {
    "jsdom": "<version selected by npm>",
    "vitest": "<version selected by npm>"
  }
}
```

The exact dependency versions should be resolved through the package manager
when implementation begins. They must remain development dependencies only.

No production dependencies should be added.

No Python package dependencies should be added.

No backend test server should be started by the script.

No Web Shell runtime files should import test-only modules.

## Component Interaction Test Contract

The first interaction test should render only:

```ts
<PermissionPromptabilityPanel authorityState="redeemed" />
```

and variants of the same component with other authority states.

The test may use Vitest module mocks for:

```text
../bridge/permissionPromptabilityClient
../bridge/permissionRecoveryClient
./shellAuthority
```

The test must mock bounded synthetic DTOs matching the existing TypeScript
contracts. It must not use real command authority tokens, app homes, plugin
source roots, raw events, raw grant rows, settings, secrets, or provider
payloads.

Required assertions:

1. With command authority unavailable, the rendered panel does not show the
   recovery action.
2. With command authority available and a `not_promptable` snapshot, the
   rendered panel does not show the recovery action.
3. With command authority available and a `promptable` snapshot, the rendered
   panel shows exactly one fixed recovery action.
4. Clicking that action calls `recoverPermissionGate` exactly once with the
   command authority token.
5. After recovery settles, `fetchPermissionPromptability` has been called
   again to refresh the snapshot.
6. The test does not import or call the capability invocation bridge.

Optional assertions, if they stay clear:

- recovery loading status appears while the recovery promise is pending;
- recovery errors render as bounded status text; and
- recovery success renders bounded recovery result fields.

## Forbidden Test Content

The interaction test must not include:

- real HTTP calls;
- local server startup;
- route-string assertions;
- `Authorization` header construction;
- `Content-Type`;
- `Idempotency-Key`;
- request bodies;
- query strings;
- prompt ids;
- request ids;
- caller controls;
- capability controls;
- provider controls;
- risk controls;
- actor controls;
- source roots;
- payload fixtures;
- grant browser controls;
- revoke browser controls;
- retry behavior;
- replay behavior;
- `localStorage`;
- `sessionStorage`;
- IndexedDB;
- cookies;
- shell authority handoff fragments; or
- screenshot expectations.

The bridge tests and architecture guards remain responsible for fixed route,
header, bodyless request, and no-idempotency assertions. ADR-060 should not
duplicate bridge internals inside component tests.

## Architecture Guard Additions

Add Python architecture guards after implementation is approved to ensure:

1. ADR-060 has been accepted before implementation completion.
2. `shell/web/package.json` adds only the approved test script and dev-only
   test dependencies for this slice.
3. No Playwright, Cypress, Puppeteer, Selenium, screenshot runner,
   `@testing-library/*`, React, backend, plugin, or production runtime test
   dependency is introduced.
4. Web Shell interaction tests are limited to the fixed
   `PermissionPromptabilityPanel` boundary.
5. Interaction tests mock promptability, recovery, and shell authority instead
   of making real HTTP calls.
6. Interaction tests avoid route strings, headers, bodies, idempotency,
   storage, prompt ids, request ids, provider payloads, retry, replay, grant
   browser controls, and revoke browser controls.
7. Interaction tests assert non-promptable hidden behavior, promptable visible
   behavior, recovery invocation, and post-recovery promptability refresh.

## Verification Plan After Approval

Run:

```sh
npm --prefix shell/web run test:interaction
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
.venv/bin/python -m unittest tests.test_architecture
git diff --check
```

Before merging the implementation branch, run the full project verification:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
npm --prefix shell/web run test:interaction
git diff --check
```

## Review Resolutions

1. Is one dev-only DOM-backed component test harness acceptable for the
   temporary Web Shell, given the explicit ADR-059 residual risk?
2. Should the harness use `jsdom` for maturity, or should implementation
   prefer a smaller DOM package if local package resolution shows a clearly
   lower-risk option?
3. Should ADR-060 remain strictly limited to `PermissionPromptabilityPanel`, or
   should it also allow a similarly narrow rendered smoke test for `ShellRoot`
   authority-state composition later?

The recommended answers are:

1. Yes, because the harness closes a specific rendered interaction gap.
2. Use `jsdom` unless implementation review finds a compelling reason to use a
   smaller equivalent.
3. Keep ADR-060 limited to `PermissionPromptabilityPanel`.

These answers are accepted for ADR-060 implementation.
