# Permission Promptability Web Shell Read Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-056 and implement a fixed, read-only Web Shell panel that displays the ADR-055 permission promptability local HTTP diagnostic.

**Architecture:** Keep backend implementation unchanged. Add browser-only contract parsing, an authority-bearing read-only bridge client, a compact Solid panel, and ShellRoot composition. Preserve ADR-055's fixed-subject, read-only boundary: no prompt creation, no grant/revoke mutation, no recovery, no retry/replay, no idempotency, no provider invocation, no source-root controls, no generic promptability inspector, and no locally computed promptability decisions.

**Tech Stack:** Markdown ADR, Python `unittest` architecture guards, SolidJS/TypeScript Web Shell, existing `fetchJson` helper, existing local shell command authority token, CSS, `npm --prefix shell/web run typecheck`, `npm --prefix shell/web run build`.

---

## File Structure

- Created before implementation:
  - `docs/adr/ADR-056-permission-promptability-web-shell-read-boundary.md`
  - `docs/superpowers/specs/2026-06-28-permission-promptability-web-shell-read-boundary-design.md`
- Modify `tests/test_architecture.py`
  - Add ADR-056 accepted-document guard.
  - Replace the ADR-055 Web Shell promptability blanket prohibition with a narrow ADR-056 allowlist.
  - Add guards for the promptability bridge, contract, panel, and ShellRoot wiring.
  - Keep prompt/recovery controls forbidden.
- Create `shell/web/src/contracts/permissionPromptability.ts`
  - Browser-side parser and TypeScript shape for ADR-055 response data.
- Create `shell/web/src/bridge/permissionPromptabilityClient.ts`
  - Read-only fixed-route client over `fetchJson`.
- Create `shell/web/src/host/PermissionPromptabilityPanel.tsx`
  - Compact diagnostic panel with command-authority-aware loading and manual refresh.
- Modify `shell/web/src/host/ShellRoot.tsx`
  - Render the new panel near existing permission diagnostics.
- Modify `shell/web/src/styles/layout.css`
  - Add only small styles if existing `dogfood-panel` patterns are insufficient.

Do not modify backend implementation files for ADR-056 unless a focused architecture guard exposes a test-only gap in ADR-055. Do not modify `kernel`, `data_layer`, `app/services`, `app/server`, `surfaces/http`, `plugins`, or backend route code for the Web Shell panel.

---

### Task 1: Add ADR-056 Architecture Guard In Red State

**Files:**
- Modify: `tests/test_architecture.py`
- Reference: `docs/adr/ADR-056-permission-promptability-web-shell-read-boundary.md`
- Reference: `docs/adr/ADR-055-permission-promptability-local-http-read-boundary.md`
- Reference: existing Web Shell guards for ADR-049, ADR-051, and ADR-052.

- [ ] **Step 1: Add the accepted ADR guard**

Add a test named:

```python
def test_permission_promptability_web_shell_read_boundary_has_accepted_adr(self) -> None:
```

It should require:

- `docs/adr/ADR-056-permission-promptability-web-shell-read-boundary.md`;
- `# ADR-056: Permission Promptability Web Shell Read Boundary`;
- `## Status\n\nAccepted`;
- `Use Option B.`;
- `GET /api/v1/permission-promptability/system-gate`;
- `Authorization: Bearer <local shell command authority token>`;
- `Promptability is diagnostic, not authority.`;
- `does not classify promptability locally`;
- `no grant/revoke mutation`;
- `no recovery`;
- `no retry/replay`;
- `no idempotency`;
- `no source-root controls`; and
- `no generic promptability`.

- [ ] **Step 2: Replace the ADR-055 no-Web-Shell promptability guard**

Replace:

```python
test_web_shell_does_not_reference_permission_promptability_http_boundary
```

with a new ADR-056 allowlist test named:

```python
def test_web_shell_permission_promptability_display_allows_only_read_surface(self) -> None:
```

It should allow promptability references only in:

- `bridge/permissionPromptabilityClient.ts`;
- `contracts/permissionPromptability.ts`;
- `host/PermissionPromptabilityPanel.tsx`;
- `host/ShellRoot.tsx`; and
- `styles/layout.css` if style selectors need a promptability-specific name.

It should assert:

- `/api/v1/permission-promptability/system-gate` appears only in `bridge/permissionPromptabilityClient.ts`;
- `ShellRoot.tsx` imports `PermissionPromptabilityPanel`;
- `ShellRoot.tsx` renders `<PermissionPromptabilityPanel authorityState={authorityState()} />`;
- `ShellRoot.tsx` contains no promptability route string, `fetchPermissionPromptability`, `Authorization`, `Idempotency-Key`, `postJson`, grant/revoke/recovery/retry/replay strings, source-root strings, browser storage strings, or handoff parsing strings.

- [ ] **Step 3: Keep prompt/recovery controls forbidden while allowing diagnostic promptability identifiers**

Update `test_web_shell_does_not_expose_permission_prompt_or_recovery_controls` so it no longer forbids all occurrences of `promptable` and `promptability`.

It should still forbid exact prompt/recovery/action symbols such as:

- `PermissionPrompt`;
- `PermissionPrompts`;
- `PermissionRecovery`;
- `permissionPrompt`;
- `permissionPrompts`;
- `permissionRecovery`;
- `promptPermission`;
- `recoverPermission`;
- `approvePermission`;
- `/api/v1/permission-prompt`;
- `/api/v1/permission-prompts`; and
- `/api/v1/permission-recovery`.

For the words `promptable` and `promptability`, it should allow only the ADR-056 promptability files listed in Step 2. It should continue to forbid text phrases such as:

- `prompt permission`;
- `recover permission`;
- `permission recovery`;
- `recovery prompt`;
- `approve permission`; and
- `approval prompt`.

Do not allow browser prompt, recovery, approval, grant, or revoke controls.

- [ ] **Step 4: Run focused red-state verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_permission_promptability_web_shell_read_boundary_has_accepted_adr tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_display_allows_only_read_surface tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls
```

Expected result: ADR guard passes, prompt/recovery guard passes, and the display allowlist test fails because the Web Shell promptability files do not exist yet.

Do not implement Web Shell files in this task.

---

### Task 2: Add Promptability Contract And Bridge

**Files:**
- Create: `shell/web/src/contracts/permissionPromptability.ts`
- Create: `shell/web/src/bridge/permissionPromptabilityClient.ts`
- Modify: `tests/test_architecture.py`
- Reference: `shell/web/src/contracts/permissionDecision.ts`
- Reference: `shell/web/src/contracts/permissionGrantAudit.ts`
- Reference: `shell/web/src/bridge/capabilityInvocationClient.ts`
- Reference: `shell/web/src/bridge/apiClient.ts`

- [ ] **Step 1: Add the TypeScript contract parser**

Create `shell/web/src/contracts/permissionPromptability.ts`.

Expose:

```ts
export interface PermissionPromptabilityResponse {
  appHome: string;
  sourceSurface: string;
  diagnosticSource: string;
  callerPluginId: string;
  capabilityName: string;
  requestedProviderId: string | null;
  selectedProviderId: string | null;
  selectedProviderPluginId: string | null;
  selectedCapabilityName: string | null;
  selectedRiskClass: string | null;
  preflightState: string;
  preflightReason: string;
  admissionState: string;
  admissionReason: string;
  permissionAllowed: boolean;
  permissionReason: string;
  callerActive: boolean;
  callerDeclaresCapability: boolean;
  handlerReady: boolean | null;
  effectiveGrantState: string;
  promptability: string;
  promptabilityReason: string;
  missingSubjectFacts: string[];
  databaseError: string | null;
  grantReadError: string | null;
  runtimeLifecycleError: string | null;
  runtimeActivationError: string | null;
  runtimeFailedImportCount: number;
  runtimeFailedEntrypointCount: number;
  runtimeFailedProviderValidationCount: number;
  sourceErrorCount: number;
  sourceConflictCount: number;
}
```

Expose:

```ts
export function parsePermissionPromptabilityResponse(
  payload: unknown,
): PermissionPromptabilityResponse
```

Parse the ADR-055 snake_case response into camelCase fields. Validate arrays
with a local `requireArray` helper that maps each element through
`requireString`. Follow the strict `null` handling pattern used by
`permissionDecision.ts`.

Do not include headers, tokens, raw payloads, request envelopes, response
envelopes, source roots, handler names, runtime module names, tracebacks, or
secret values.

- [ ] **Step 2: Add the fixed bridge client**

Create `shell/web/src/bridge/permissionPromptabilityClient.ts`.

Expose:

```ts
export async function fetchPermissionPromptability(options: {
  authorityToken: string;
  apiBase?: string;
  signal?: AbortSignal;
}): Promise<PermissionPromptabilityResponse>
```

Implementation requirements:

- validate `authorityToken` with a local `requireUnpaddedHeaderValue` helper;
- call `fetchJson<unknown>("/api/v1/permission-promptability/system-gate", ...)`;
- pass `apiBase` and `signal`;
- set only `Authorization: \`Bearer ${authorityToken}\`` in request headers;
- parse with `parsePermissionPromptabilityResponse`;
- do not use `postJson`;
- do not send query parameters;
- do not send a body;
- do not send `Idempotency-Key`;
- do not read `window.location`, `localStorage`, `sessionStorage`, `indexedDB`,
  `document.cookie`, or handoff fragments;
- do not accept caller/capability/provider/payload/risk/actor/source-root
  options; and
- do not locally compute promptability.

- [ ] **Step 3: Add bridge and contract architecture guards**

In `tests/test_architecture.py`, add:

```python
def test_web_shell_permission_promptability_client_is_authorized_read_only(self) -> None:
```

Assert:

- route string appears only in `bridge/permissionPromptabilityClient.ts`;
- `shell_web_function_option_names(..., "fetchPermissionPromptability")` equals
  `frozenset({"authorityToken", "apiBase", "signal"})`;
- client contains `fetchJson<unknown>(`;
- client contains `"/api/v1/permission-promptability/system-gate"`;
- client contains `Authorization: \`Bearer ${authorityToken}\``;
- client contains `parsePermissionPromptabilityResponse`;
- client does not contain `postJson`, `Idempotency-Key`, `new URLSearchParams`,
  `body:`, `method:`, `caller_plugin_id`, `capability_name`, `provider_id`,
  `payload`, `risk_class`, `actor_id`, `source_root`, `plugin_source_root`,
  `localStorage`, `sessionStorage`, `indexedDB`, `document.cookie`,
  `window.location.hash`, or `branespace_handoff`.

Add:

```python
def test_web_shell_permission_promptability_contract_is_bounded(self) -> None:
```

Assert the interface fields exactly match Step 1 and parser snippets map all
snake_case fields. Forbid raw payloads, headers, `Authorization`,
`Idempotency-Key`, request envelopes, response envelopes, handlers, modules,
source roots, plugin source roots, tracebacks, and secret/token strings.

- [ ] **Step 4: Run focused verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_client_is_authorized_read_only tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_contract_is_bounded
npm --prefix shell/web run typecheck
```

Expected result: architecture guards and typecheck pass after this task.

Do not add the visible panel in this task.

---

### Task 3: Add Promptability Panel And ShellRoot Composition

**Files:**
- Create: `shell/web/src/host/PermissionPromptabilityPanel.tsx`
- Modify: `shell/web/src/host/ShellRoot.tsx`
- Modify: `shell/web/src/styles/layout.css`
- Modify: `tests/test_architecture.py`
- Reference: `shell/web/src/host/PermissionDecisionPanel.tsx`
- Reference: `shell/web/src/host/CapabilityInvocationDogfood.tsx`
- Reference: `shell/web/src/host/shellAuthority.ts`

- [ ] **Step 1: Add the panel component**

Create `shell/web/src/host/PermissionPromptabilityPanel.tsx`.

Props:

```ts
interface PermissionPromptabilityPanelProps {
  authorityState: ShellAuthorityBootstrapState;
}
```

Behavior:

- compute authority availability from
  `props.authorityState === "redeemed" && getCommandAuthorityToken() !== undefined`;
- when authority is unavailable, clear snapshot/error/loading and render a
  bounded `No authority` state without issuing a request;
- when authority becomes available, read once using `fetchPermissionPromptability`;
- provide a manual `Refresh` button that re-reads only when authority is
  available and not already loading;
- on API or parse failure, display a bounded error via `ApiClientError`;
- do not render or store authority tokens.

Display:

- panel title: `Permission promptability`;
- status badge:
  - `Promptable` for `promptability === "promptable"`;
  - `Not promptable` for `promptability === "not_promptable"`;
  - `No authority` when authority is unavailable;
  - `Failed` when a fetch or parse error is present;
  - `Checking` while loading the initial snapshot;
- summary from `promptabilityReason`, loading state, no-authority state, or
  error state;
- diagnostic rows for:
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

Use the existing `dogfood-panel`, `dogfood-panel__header`, `dogfood-title`,
`dogfood-summary`, `shell-button`, `status-message`, and `dogfood-result`
styles where possible. Add only a small `.permission-promptability-panel`
selector if needed for overflow/background consistency.

Do not add forms, inputs, selects, textareas, contenteditable elements, grant,
revoke, approve, recover, retry, replay, prompt, provider selector, payload
editor, command history, source-root control, browser storage, or idempotency
behavior.

- [ ] **Step 2: Mount from ShellRoot**

Modify `shell/web/src/host/ShellRoot.tsx`:

- import `PermissionPromptabilityPanel`;
- render `<PermissionPromptabilityPanel authorityState={authorityState()} />`
  after `<PermissionDecisionPanel />` and before `<PermissionGrantAuditPanel />`.

Do not add route strings, authorization headers, fetch calls, idempotency, or
permission mutation behavior to `ShellRoot`.

- [ ] **Step 3: Add panel architecture guard**

In `tests/test_architecture.py`, add:

```python
def test_web_shell_permission_promptability_panel_is_read_only(self) -> None:
```

Assert:

- `ShellRoot.tsx` imports and renders the panel;
- panel source contains `fetchPermissionPromptability`;
- panel source contains `getCommandAuthorityToken`;
- panel source contains `Permission promptability`;
- panel source contains `Refresh`;
- style source contains `permission-promptability-panel` if the selector is
  added;
- combined promptability sources do not contain:
  - `<form`;
  - `<input`;
  - `<textarea`;
  - `<select`;
  - `contenteditable`;
  - `postJson`;
  - `Idempotency-Key`;
  - `generateCapabilityInvocationIdempotencyKey`;
  - `invokeSystemProviderProbe`;
  - `permission-grants grant`;
  - `permission-grants revoke`;
  - `grantPermission`;
  - `revokePermission`;
  - `Approve`;
  - `Recover`;
  - `Retry`;
  - `Replay`;
  - `Provider selector`;
  - `payload editor`;
  - `Command history`;
  - `plugin_source_root`;
  - `source_root`;
  - `localStorage`;
  - `sessionStorage`;
  - `indexedDB`;
  - `document.cookie`;
  - `window.location.hash`; and
  - `branespace_handoff`.

Allow `Authorization` only in the bridge file, not in the panel or ShellRoot.

- [ ] **Step 4: Run focused verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_display_allows_only_read_surface tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_panel_is_read_only tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected result: focused architecture tests and frontend verification pass.

---

### Task 4: Tighten Boundary Guards And Run Architecture Suite

**Files:**
- Modify: `tests/test_architecture.py`
- Reference: all promptability ADR-054 through ADR-056 guards.

- [ ] **Step 1: Review guard interactions**

Check these existing tests for unintended broad failures or too-loose
allowances after ADR-056:

- `test_web_shell_does_not_expose_permission_gate_probe_controls`;
- `test_web_shell_does_not_expose_permission_prompt_or_recovery_controls`;
- `test_web_shell_permission_decision_display_allows_only_read_surface`;
- `test_web_shell_permission_audit_display_allows_only_read_surface`;
- `test_web_shell_permission_decision_panel_is_read_only`;
- `test_web_shell_permission_audit_panel_is_read_only`;
- `test_python_runtime_only_exposes_accepted_permission_promptability_read_boundary`;
- `test_permission_promptability_http_route_is_fixed_read_only_boundary`; and
- `test_permission_promptability_reader_shape_is_fixed_subject`.

Do not loosen prompt/recovery, mutation, backend, source-root, plugin import, or
runtime guards just to make new files pass. Add narrow allowlists only for the
ADR-056 contract, bridge, panel, ShellRoot import/render, and optional style
selector.

- [ ] **Step 2: Ensure accepted ADR docs remain consistent**

ADR-054 and ADR-055 may continue to say that their own scopes do not include
Web Shell display. Do not rewrite past ADR decisions except for spelling or
obvious test brittleness. ADR-056 is the document that permits Web Shell
promptability display.

- [ ] **Step 3: Run architecture verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected result: architecture tests pass.

---

### Task 5: Full Verification And Review

**Files:**
- All files changed by ADR-056.

- [ ] **Step 1: Run full verification**

Run:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

The known `httpx2/_models.py:397` deprecation warning may appear during HTTP
tests and is not a failure by itself.

- [ ] **Step 2: Inspect git state**

Run:

```sh
git status --short --branch
git diff --stat
```

Expected state before final review:

- current branch: `codex/adr-056-permission-promptability-web-shell-read-boundary`;
- changes are limited to ADR-056 docs, plan, Web Shell promptability files,
  `ShellRoot`, styles, and architecture tests;
- no backend implementation changes;
- no plugin source changes;
- no generated build artifacts.

- [ ] **Step 3: Final subagent reviews**

Use the subagent-driven workflow:

1. After each implementation task, run a spec-compliance subagent review.
2. After spec compliance passes, run a code-quality subagent review.
3. After all tasks pass, run one final full-change review.

Do not merge until the full verification commands pass and final review has no
blocking findings.
