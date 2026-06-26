# Capability Preflight Web Shell Diagnostics Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-052 and enrich the existing Web Shell `Capability probe` panel with bounded, read-only local HTTP preflight diagnostics for the fixed system provider probe flow.

**Architecture:** Keep the existing ADR-043/ADR-044 client, authority, preflight, and invoke paths. Add an ADR and architecture guards, then render more fields already present in `CapabilityInvocationPreflightResponse`. Do not add a new endpoint, new bridge function, new contract shape, provider/caller/capability inputs, permission mutation UX, storage, replay, or backend implementation changes.

**Tech Stack:** Markdown ADR, Python `unittest` architecture guards, SolidJS/TypeScript Web Shell, existing `fetchJson`/`postJson` capability invocation bridge, CSS already present in `layout.css`, `npm --prefix shell/web run typecheck`, `npm --prefix shell/web run build`.

---

## File Structure

- Create `docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md`
  - Accepted ADR derived from the approved design spec.
- Modify `tests/test_architecture.py`
  - Add architecture guards for the enriched read-only preflight display.
  - Keep existing fixed-probe, memory-only, authority, idempotency, and permission mutation guards intact.
- Modify `shell/web/src/host/CapabilityInvocationDogfood.tsx`
  - Replace the two-row preflight result display with bounded diagnostic rows using fields already parsed by `CapabilityInvocationPreflightResponse`.
  - Add small local formatting helpers for nullable strings and nullable booleans.

Do not modify `shell/web/src/contracts/capabilityInvocation.ts` or `shell/web/src/bridge/capabilityInvocationClient.ts` unless implementation proves an accepted ADR-044 response field is missing. The current contract already exposes the ADR-052 fields.

Do not modify Python backend implementation files. ADR-052 is a Web Shell display and architecture-guard change only.

---

### Task 1: Add ADR-052

**Files:**
- Create: `docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md`
- Reference: `docs/superpowers/specs/2026-06-26-capability-preflight-web-shell-diagnostics-boundary-design.md`
- Reference: `docs/adr/ADR-043-web-shell-capability-invocation-dogfood-boundary.md`
- Reference: `docs/adr/ADR-044-authenticated-local-http-capability-invocation-preflight.md`
- Reference: `docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md`

- [ ] **Step 1: Write the ADR file**

Create `docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md` with this content:

````markdown
# ADR-052: Capability Preflight Web Shell Diagnostics Boundary

Date: 2026-06-26

## Status

Accepted

## Context

ADR-043 added the first narrow Web Shell capability invocation dogfood control.
That control invokes one fixed local capability through the existing local HTTP
command route.

ADR-044 added an authenticated local HTTP preflight endpoint for the same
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

## Decision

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

ADR-052 does not add new HTTP routes, new bridge endpoints, new request
parameters, or new response fields unless implementation proves that the
existing contract is missing a field already present in the accepted ADR-044
response shape.

If a parser guard is adjusted, the change must stay bounded to the existing
preflight response shape and must not retain raw payloads, headers, tracebacks,
tokens, source paths, provider payloads, permission grant rows, or event
payloads.

## Architecture Guards

Architecture tests must make the boundary explicit:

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

## Consequences

The Web Shell can explain fixed probe readiness with the same bounded data that
the local HTTP preflight endpoint already returns.

The browser still has no generic preflight inspector, no provider selector, no
payload editor, no source-root controls, no grant/revoke/prompt UX, and no new
mutation path.

The existing capability probe invoke command remains the only mutation in the
panel and continues to be gated by local command authority, preflight
readiness, and bounded idempotency.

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
````

- [ ] **Step 2: Verify the ADR text references the intended scope**

Run:

```bash
rg -n "ADR-052|Option B|Capability probe|No new HTTP endpoint|Architecture tests" docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md
```

Expected: output includes the ADR title, Option B, the existing `Capability probe`, the no-new-endpoint acceptance criterion, and architecture guard language.

- [ ] **Step 3: Commit the ADR**

Run:

```bash
git add docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md
git commit -m "Add capability preflight Web Shell diagnostics ADR"
```

Expected: commit succeeds with only the ADR file staged.

---

### Task 2: Add Failing Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`
- Test: `tests/test_architecture.py`

- [ ] **Step 1: Add a focused ADR-052 Web Shell guard**

In `tests/test_architecture.py`, add this test immediately after
`test_web_shell_capability_invocation_is_fixed_probe_only`:

```python
    def test_web_shell_capability_preflight_diagnostics_display_is_read_only(
        self,
    ) -> None:
        sources = shell_web_source_map()
        dogfood_source = shell_web_required_source(
            sources,
            "host/CapabilityInvocationDogfood.tsx",
        )
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        contract_source = shell_web_required_source(
            sources,
            "contracts/capabilityInvocation.ts",
        )

        preflight_route_files = shell_web_files_containing(
            sources,
            "/api/v1/capability-invocations/local-http-preflight",
        )

        self.assertEqual(
            preflight_route_files,
            ("bridge/capabilityInvocationClient.ts",),
        )
        self.assertEqual(
            shell_web_function_option_names(
                client_source,
                "preflightSystemProviderProbe",
            ),
            frozenset({"authorityToken", "apiBase"}),
        )
        self.assertIn("preflightSystemProviderProbe", dogfood_source)
        self.assertIn("CapabilityInvocationPreflightResponse", contract_source)
        self.assertIn("preflightState: string", contract_source)
        self.assertIn("preflightReason: string", contract_source)
        self.assertIn("commandOrigin: string", contract_source)
        self.assertIn("commandAllowed: boolean", contract_source)
        self.assertIn("commandReason: string", contract_source)
        self.assertIn("callerPluginId: string", contract_source)
        self.assertIn("capabilityName: string", contract_source)
        self.assertIn("requestedProviderId: string | null", contract_source)
        self.assertIn("selectedProviderId: string | null", contract_source)
        self.assertIn(
            "selectedProviderPluginId: string | null",
            contract_source,
        )
        self.assertIn("selectedCapabilityName: string | null", contract_source)
        self.assertIn("selectedRiskClass: string | null", contract_source)
        self.assertIn("handlerReady: boolean | null", contract_source)

        expected_display_snippets = (
            "Readiness",
            "Readiness reason",
            "Command origin",
            "Command allowed",
            "Command reason",
            "Caller",
            "Capability",
            "Requested provider",
            "Selected provider",
            "Selected provider plugin",
            "Selected capability",
            "Selected risk",
            "Handler ready",
            "snapshot().commandOrigin",
            "formatBoolean(snapshot().commandAllowed)",
            "snapshot().commandReason",
            "snapshot().callerPluginId",
            "snapshot().capabilityName",
            "formatNullable(snapshot().requestedProviderId)",
            "formatNullable(snapshot().selectedProviderId)",
            "formatNullable(snapshot().selectedProviderPluginId)",
            "formatNullable(snapshot().selectedCapabilityName)",
            "formatNullable(snapshot().selectedRiskClass)",
            "formatNullableBoolean(snapshot().handlerReady)",
        )
        for snippet in expected_display_snippets:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, dogfood_source)

        forbidden_display_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "contentEditable",
            "Provider selector",
            "provider selector",
            "provider dropdown",
            "payload editor",
            "JSON editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve",
            "Prompt",
        )
        offenders = [
            symbol for symbol in forbidden_display_symbols if symbol in dogfood_source
        ]

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Run the new focused test and verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_capability_preflight_diagnostics_display_is_read_only
```

Expected: FAIL because `CapabilityInvocationDogfood.tsx` does not yet contain the new display rows such as `Command origin`.

- [ ] **Step 3: Run the architecture suite and verify the expected failure is isolated**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: FAIL with the new ADR-052 guard. No unrelated architecture failures should appear.

- [ ] **Step 4: Commit the failing guard**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Test capability preflight Web Shell diagnostics boundary"
```

Expected: commit succeeds with only `tests/test_architecture.py` staged.

---

### Task 3: Add The Capability Preflight Diagnostics Display

**Files:**
- Modify: `shell/web/src/host/CapabilityInvocationDogfood.tsx`
- Test: `tests/test_architecture.py`
- Verify: `npm --prefix shell/web run typecheck`
- Verify: `npm --prefix shell/web run build`

- [ ] **Step 1: Replace the preflight result `<dl>` block**

In `shell/web/src/host/CapabilityInvocationDogfood.tsx`, replace the current
preflight `<dl>` inside this block:

```tsx
      <Show when={!preflightLoading() && !preflightError() && preflight()}>
        {(snapshot) => (
          <dl class="dogfood-result" aria-live="polite">
            <div class="dogfood-result__row">
              <dt>Readiness</dt>
              <dd>{snapshot().preflightState}</dd>
            </div>
            <div class="dogfood-result__row">
              <dt>Readiness reason</dt>
              <dd>{snapshot().preflightReason}</dd>
            </div>
          </dl>
        )}
      </Show>
```

with this expanded read-only display:

```tsx
      <Show when={!preflightLoading() && !preflightError() && preflight()}>
        {(snapshot) => (
          <dl class="dogfood-result" aria-live="polite">
            <DogfoodResultRow
              label="Readiness"
              value={snapshot().preflightState}
            />
            <DogfoodResultRow
              label="Readiness reason"
              value={snapshot().preflightReason}
            />
            <DogfoodResultRow
              label="Command origin"
              value={snapshot().commandOrigin}
            />
            <DogfoodResultRow
              label="Command allowed"
              value={formatBoolean(snapshot().commandAllowed)}
            />
            <DogfoodResultRow
              label="Command reason"
              value={snapshot().commandReason}
            />
            <DogfoodResultRow label="Caller" value={snapshot().callerPluginId} />
            <DogfoodResultRow
              label="Capability"
              value={snapshot().capabilityName}
            />
            <DogfoodResultRow
              label="Requested provider"
              value={formatNullable(snapshot().requestedProviderId)}
            />
            <DogfoodResultRow
              label="Selected provider"
              value={formatNullable(snapshot().selectedProviderId)}
            />
            <DogfoodResultRow
              label="Selected provider plugin"
              value={formatNullable(snapshot().selectedProviderPluginId)}
            />
            <DogfoodResultRow
              label="Selected capability"
              value={formatNullable(snapshot().selectedCapabilityName)}
            />
            <DogfoodResultRow
              label="Selected risk"
              value={formatNullable(snapshot().selectedRiskClass)}
            />
            <DogfoodResultRow
              label="Handler ready"
              value={formatNullableBoolean(snapshot().handlerReady)}
            />
          </dl>
        )}
      </Show>
```

- [ ] **Step 2: Replace the invocation result manual rows**

In the later invocation-result `<dl>`, replace the first two manual rows:

```tsx
            <div class="dogfood-result__row">
              <dt>State</dt>
              <dd>{snapshot().resultState}</dd>
            </div>
            <div class="dogfood-result__row">
              <dt>Reason</dt>
              <dd>{snapshot().resultReason}</dd>
            </div>
```

with:

```tsx
            <DogfoodResultRow label="State" value={snapshot().resultState} />
            <DogfoodResultRow label="Reason" value={snapshot().resultReason} />
```

Leave the existing conditional provider, probe, and trace rows unchanged.

- [ ] **Step 3: Add local formatting helpers**

Add these helper functions after `generateCapabilityInvocationIdempotencyKey`
and before `probeStateLabel`:

```tsx
function DogfoodResultRow(props: { label: string; value: string }) {
  return (
    <div class="dogfood-result__row">
      <dt>{props.label}</dt>
      <dd>{props.value}</dd>
    </div>
  );
}

function formatNullable(value: string | null): string {
  return value ?? "none";
}

function formatBoolean(value: boolean): string {
  return value ? "yes" : "no";
}

function formatNullableBoolean(value: boolean | null): string {
  if (value === null) {
    return "unknown";
  }
  return formatBoolean(value);
}
```

- [ ] **Step 4: Run the focused architecture test and verify it passes**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_capability_preflight_diagnostics_display_is_read_only
```

Expected: PASS.

- [ ] **Step 5: Run the full architecture suite**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass.

- [ ] **Step 6: Run Web Shell typecheck**

Run:

```bash
npm --prefix shell/web run typecheck
```

Expected: typecheck passes.

- [ ] **Step 7: Run Web Shell build**

Run:

```bash
npm --prefix shell/web run build
```

Expected: build passes.

- [ ] **Step 8: Commit the display**

Run:

```bash
git add shell/web/src/host/CapabilityInvocationDogfood.tsx
git commit -m "Add capability preflight Web Shell diagnostics display"
```

Expected: commit succeeds with only `CapabilityInvocationDogfood.tsx` staged.

---

### Task 4: Run Focused Regression Verification

**Files:**
- Verify: `tests/test_architecture.py`
- Verify: `shell/web/src/host/CapabilityInvocationDogfood.tsx`
- Verify: `shell/web/src/contracts/capabilityInvocation.ts`
- Verify: `shell/web/src/bridge/capabilityInvocationClient.ts`

- [ ] **Step 1: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass.

- [ ] **Step 2: Run Web Shell typecheck**

Run:

```bash
npm --prefix shell/web run typecheck
```

Expected: typecheck passes.

- [ ] **Step 3: Run Web Shell build**

Run:

```bash
npm --prefix shell/web run build
```

Expected: build passes.

- [ ] **Step 4: Run ruff on the changed Python file**

Run:

```bash
.venv/bin/python -m ruff check tests/test_architecture.py
```

Expected: `All checks passed!`

- [ ] **Step 5: Run format check on the changed Python file**

Run:

```bash
.venv/bin/python -m ruff format --check tests/test_architecture.py
```

Expected: file is already formatted.

- [ ] **Step 6: Run diff whitespace check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 7: Commit verification-only fixes if needed**

If focused verification required a small formatting or guard correction, commit
it:

```bash
git add tests/test_architecture.py shell/web/src/host/CapabilityInvocationDogfood.tsx
git commit -m "Tighten capability preflight Web Shell diagnostics boundary"
```

Expected: commit exists only if a real fix was made. Do not create an empty
commit.

---

### Task 5: Full Verification And Handoff

**Files:**
- Verify: full repository

- [ ] **Step 1: Run the full Python test suite**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: all tests pass. The existing `httpx2/_models.py:397:
DeprecationWarning` may appear during HTTP tests and is not a failure.

- [ ] **Step 2: Run full ruff checks**

Run:

```bash
.venv/bin/python -m ruff check .
```

Expected: `All checks passed!`

- [ ] **Step 3: Run full formatting check**

Run:

```bash
.venv/bin/python -m ruff format --check .
```

Expected: all files are already formatted.

- [ ] **Step 4: Run Web Shell typecheck**

Run:

```bash
npm --prefix shell/web run typecheck
```

Expected: typecheck passes.

- [ ] **Step 5: Run Web Shell build**

Run:

```bash
npm --prefix shell/web run build
```

Expected: build passes.

- [ ] **Step 6: Run final diff check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 7: Confirm branch state**

Run:

```bash
git status --short --branch
git log --oneline -10
```

Expected: branch is `codex/adr-052-capability-preflight-web-shell-diagnostics-boundary`; worktree is clean; recent commits show the ADR-052 design, ADR, architecture guard, display, and any verification-only fix.

- [ ] **Step 8: Report results**

Summarize:

- ADR-052 added;
- existing `Capability probe` panel enriched with bounded read-only local HTTP preflight diagnostics;
- no new endpoint, bridge function, contract shape, backend implementation, grant/revoke UX, provider selector, source-root controls, storage, replay, or background polling added;
- focused and full verification results;
- known warnings, especially the existing `httpx2` deprecation warning if it appears.
