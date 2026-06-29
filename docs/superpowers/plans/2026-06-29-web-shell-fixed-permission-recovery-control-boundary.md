# Web Shell Fixed Permission Recovery Control Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the ADR-059 temporary Web Shell dogfood control that invokes the fixed ADR-058 local HTTP permission recovery command only when the fixed promptability snapshot is `promptable`.

**Architecture:** Keep the backend unchanged. Add one bounded browser recovery contract, one narrow bridge that performs a bodyless fixed `POST`, and one hidden-until-promptable action inside the existing `PermissionPromptabilityPanel`. Preserve the temporary Web Shell boundary: no generic permission UI, no grant/revoke browser controls, no prompt persistence, no retry/replay, no idempotency, no route strings outside the bridge, and no final shell assumptions.

**Tech Stack:** Python `unittest` architecture guards, SolidJS/TypeScript Web Shell, existing local shell command authority token, direct browser `fetch` inside one bridge client, existing CSS panel patterns, `npm --prefix shell/web run typecheck`, `npm --prefix shell/web run build`.

---

## Boundary Audit Summary

The pre-plan audit found these constraints:

- `shell/web/src/host/PermissionPromptabilityPanel.tsx` already owns command-authority-aware promptability reads, a read sequence guard, bounded status text, and compact result rows. Extend that file; do not create a separate recovery panel.
- `shell/web/src/bridge/apiClient.ts` has `postJson`, but it always sends `Content-Type: application/json` and a JSON body. ADR-059 requires no body and no `Content-Type`, so the recovery bridge should use a private, local bodyless `fetch` wrapper rather than introduce a generic helper.
- `shell/web/src/host/ShellRoot.tsx` already mounts `PermissionPromptabilityPanel`. It must stay ignorant of the recovery route, bridge, headers, bodylessness, idempotency, and response contract.
- Existing architecture guards broadly forbid Web Shell recovery. Replace the blanket prohibition with an exact ADR-059 allowlist and add focused guards for the one fixed recovery route, contract, client, and panel action.
- There is no frontend unit-test runner in `shell/web/package.json`. Use Python architecture guards plus TypeScript typecheck and Vite build.

## File Structure

- Created before implementation:
  - `docs/adr/ADR-059-web-shell-fixed-permission-recovery-control-boundary.md`
  - `docs/superpowers/specs/2026-06-29-web-shell-fixed-permission-recovery-control-boundary-design.md`
- Create:
  - `shell/web/src/contracts/permissionRecovery.ts`
  - `shell/web/src/bridge/permissionRecoveryClient.ts`
- Modify:
  - `tests/test_architecture.py`
  - `shell/web/src/host/PermissionPromptabilityPanel.tsx`
  - `shell/web/src/styles/layout.css`
- Do not modify:
  - `branespace/kernel/**`
  - `branespace/data_layer/**`
  - `branespace/app/services/**`
  - `branespace/app/server/**`
  - `branespace/surfaces/http/**`
  - `plugins/**`
  - `shell/web/src/host/ShellRoot.tsx`
  - `shell/web/src/bridge/apiClient.ts`
  - migrations

Stop and revise the design if implementation pressure appears to add a generic permission-management browser surface, generic recovery endpoint, prompt ids, request ids, idempotency keys, request bodies, provider invocation, denied-request retry or replay, prompt persistence, settings/secrets handling, jobs, runs, branes, relations, or backend changes.

---

### Task 1: Add ADR-059 Architecture Guards In Red State

**Files:**
- Modify: `tests/test_architecture.py`
- Reference: `docs/adr/ADR-059-web-shell-fixed-permission-recovery-control-boundary.md`
- Reference: `docs/superpowers/specs/2026-06-29-web-shell-fixed-permission-recovery-control-boundary-design.md`

- [ ] **Step 1: Add Web Shell recovery constants near the existing promptability constants**

Add this constant block near `ADR_056_PROMPTABILITY_WEB_SHELL_FILES`:

```python
WEB_SHELL_PERMISSION_RECOVERY_ROUTE = "/api/v1/permission-recovery/system-gate"
ADR_059_WEB_SHELL_RECOVERY_FILES = frozenset(
    {
        "bridge/permissionRecoveryClient.ts",
        "contracts/permissionRecovery.ts",
        "host/PermissionPromptabilityPanel.tsx",
        "styles/layout.css",
    }
)
```

- [ ] **Step 2: Add the ADR-059 accepted-document guard**

Add this test near the ADR-058 guard in `ArchitectureBoundaryTests`:

```python
def test_web_shell_fixed_permission_recovery_control_boundary_has_accepted_adr(
    self,
) -> None:
    adr_path = (
        PROJECT_ROOT
        / "docs"
        / "adr"
        / "ADR-059-web-shell-fixed-permission-recovery-control-boundary.md"
    )
    self.assertTrue(adr_path.is_file())
    source = adr_path.read_text(encoding="utf-8")
    required_snippets = (
        "# ADR-059: Web Shell Fixed Permission Recovery Control Boundary",
        "## Status\n\nAccepted",
        "Use Option B.",
        "POST /api/v1/permission-recovery/system-gate",
        "hidden unless the current snapshot is promptable",
        "no body",
        "no query string",
        "no `Idempotency-Key`",
        "does not create final shell architecture",
        "does not replay denied requests",
    )
    normalized_source = re.sub(r"\s+", " ", source)
    for snippet in required_snippets:
        with self.subTest(snippet=snippet):
            if "\n" in snippet:
                self.assertIn(snippet, source)
            else:
                self.assertIn(re.sub(r"\s+", " ", snippet), normalized_source)
```

- [ ] **Step 3: Replace the Web Shell recovery blanket prohibition with an exact allowlist**

In `test_web_shell_does_not_expose_permission_prompt_or_recovery_controls`, keep prompt, approval, generic grant, generic revoke, retry, and replay controls forbidden everywhere. Allow the new recovery route and recovery identifiers only in ADR-059 files.

Replace the `recovery_surface_offenders` calculation with:

```python
recovery_surface_offenders = tuple(
    f"{relative_path} references {symbol}"
    for relative_path, source in sorted(sources.items())
    for symbol in (
        "/api/v1/permission-recovery",
        "/api/v1/permission-recovery/system-gate",
        "/api/v1/permission-prompts",
        "recover-system-gate",
        "recover_system_permission_gate_prompt",
        "PermissionRecovery",
    )
    if symbol in source
    if not (
        relative_path == "bridge/permissionRecoveryClient.ts"
        and symbol in {
            "/api/v1/permission-recovery",
            "/api/v1/permission-recovery/system-gate",
        }
    )
    if not (
        relative_path in ADR_059_WEB_SHELL_RECOVERY_FILES
        and symbol == "PermissionRecovery"
    )
)
```

Then update `exact_offenders` so `PermissionRecovery` and `permissionRecovery`
are allowed only in ADR-059 files, and recovery route literals are allowed
only in the bridge:

```python
exact_offenders = tuple(
    f"{relative_path} references {symbol}"
    for relative_path, source in sorted(sources.items())
    for symbol in forbidden_exact_symbols
    if exact_prompt_symbol_is_present(source, symbol)
    if not (
        relative_path in ADR_059_WEB_SHELL_RECOVERY_FILES
        and symbol in {"PermissionRecovery", "permissionRecovery"}
    )
    if not (
        relative_path == "bridge/permissionRecoveryClient.ts"
        and symbol
        in {
            "/api/v1/permission-recovery",
            "/api/v1/permission-recovery/system-gate",
        }
    )
)
```

Keep `promptPermission`, `approvePermission`, `/api/v1/permission-prompt`, `/api/v1/permission-prompts`, and generic grant/revoke/retry/replay controls forbidden.

- [ ] **Step 4: Add the fixed Web Shell recovery surface allowlist guard**

Add this test after `test_web_shell_permission_promptability_display_allows_only_read_surface`:

```python
def test_web_shell_permission_recovery_control_allows_only_fixed_surface(self) -> None:
    sources = shell_web_source_map()
    route_files = shell_web_files_containing(
        sources,
        WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
    )
    self.assertEqual(route_files, ("bridge/permissionRecoveryClient.ts",))

    allowed_files = ADR_059_WEB_SHELL_RECOVERY_FILES
    recovery_symbols = (
        "PermissionRecoveryResponse",
        "parsePermissionRecoveryResponse",
        "recoverPermissionGate",
    )
    offenders = tuple(
        f"{relative_path} references {symbol}"
        for relative_path, source in sorted(sources.items())
        for symbol in recovery_symbols
        if symbol in source
        if relative_path not in allowed_files
    )
    self.assertEqual(offenders, ())

    shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
    shell_root_forbidden_symbols = (
        WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
        "permissionRecovery",
        "PermissionRecovery",
        "recoverPermissionGate",
        "Authorization",
        "Idempotency-Key",
        "Content-Type",
        "body:",
        "prompt_id",
        "request_id",
        "retry",
        "replay",
    )
    self.assertEqual(
        [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
        [],
    )
```

Expected red-state failure: `bridge/permissionRecoveryClient.ts` does not exist, so the route file assertion fails.

- [ ] **Step 5: Add the bounded recovery contract guard**

Add this test near `test_web_shell_permission_promptability_contract_is_bounded`:

```python
def test_web_shell_permission_recovery_contract_is_bounded(self) -> None:
    sources = shell_web_source_map()
    contract_source = shell_web_required_source(
        sources,
        "contracts/permissionRecovery.ts",
    )
    response_interface_match = re.search(
        r"export interface PermissionRecoveryResponse \{(?P<body>.*?)\n\}",
        contract_source,
        flags=re.DOTALL,
    )
    self.assertIsNotNone(response_interface_match)
    assert response_interface_match is not None

    fields = {
        match.group("name"): match.group("type").strip()
        for match in re.finditer(
            r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
            response_interface_match.group("body"),
            flags=re.MULTILINE,
        )
    }
    self.assertEqual(
        fields,
        {
            "recoveryState": "string",
            "recoveryReason": "string",
            "callerPluginId": "string",
            "capabilityName": "string",
            "selectedProviderId": "string | null",
            "selectedRiskClass": "string | null",
            "promptability": "string",
            "promptabilityReason": "string",
            "effectiveGrantStateBefore": "string",
            "grantStatus": "string | null",
            "grantedBy": "string | null",
            "grantedAt": "string | null",
            "alreadyGranted": "boolean",
            "reactivated": "boolean",
        },
    )
    self.assertIn("export function parsePermissionRecoveryResponse(", contract_source)
    forbidden_symbols = (
        "appHome",
        "app_home",
        "commandName",
        "command_name",
        "commandOrigin",
        "command_origin",
        "headers",
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "promptId",
        "prompt_id",
        "requestId",
        "request_id",
        "sourceRoot",
        "source_root",
        "pluginSourceRoot",
        "plugin_source_root",
        "raw",
        "payload",
        "Traceback",
        "traceback",
        "secret",
        "token",
    )
    self.assertEqual(
        [symbol for symbol in forbidden_symbols if symbol in contract_source],
        [],
    )
```

Expected red-state failure: `contracts/permissionRecovery.ts` does not exist.

- [ ] **Step 6: Add the fixed bodyless recovery bridge guard**

Add this test near `test_web_shell_permission_promptability_client_is_authorized_read_only`:

```python
def test_web_shell_permission_recovery_client_is_fixed_bodyless_post(self) -> None:
    sources = shell_web_source_map()
    client_source = shell_web_required_source(
        sources,
        "bridge/permissionRecoveryClient.ts",
    )
    self.assertEqual(
        shell_web_function_option_names(client_source, "recoverPermissionGate"),
        frozenset({"authorityToken", "apiBase", "signal"}),
    )
    self.assertIn(WEB_SHELL_PERMISSION_RECOVERY_ROUTE, client_source)
    self.assertIn('method: "POST"', client_source)
    self.assertIn('Accept: "application/json"', client_source)
    self.assertIn("Authorization: `Bearer ${authorityToken}`", client_source)
    self.assertIn("parsePermissionRecoveryResponse", client_source)
    self.assertNotIn("postJson", client_source)
    forbidden_symbols = (
        "Content-Type",
        "Idempotency-Key",
        "body:",
        "JSON.stringify",
        "new URLSearchParams",
        "caller_plugin_id",
        "capability_name",
        "provider_id",
        "payload",
        "risk_class",
        "actor_id",
        "prompt_id",
        "request_id",
        "source_root",
        "plugin_source_root",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "document.cookie",
        "window.location.hash",
        "branespace_handoff",
        "/api/v1/capability-invocations",
        "retry",
        "replay",
    )
    self.assertEqual(
        [symbol for symbol in forbidden_symbols if symbol in client_source],
        [],
    )
```

Expected red-state failure: `bridge/permissionRecoveryClient.ts` does not exist.

- [ ] **Step 7: Replace the promptability panel read-only guard with a fixed-recovery guard**

Rename `test_web_shell_permission_promptability_panel_is_read_only` to:

```python
def test_web_shell_permission_promptability_panel_has_only_fixed_recovery_control(
    self,
) -> None:
```

Keep the existing assertions for `PermissionPromptabilityPanel`, `fetchPermissionPromptability`, `getCommandAuthorityToken`, `Permission promptability`, and `Refresh`. Add these assertions:

```python
self.assertIn(
    'import { recoverPermissionGate } from "../bridge/permissionRecoveryClient";',
    panel_source,
)
self.assertIn(
    'import type { PermissionRecoveryResponse } from "../contracts/permissionRecovery";',
    panel_source,
)
self.assertIn("const recoveryAvailable = createMemo(", panel_source)
self.assertIn('snapshot()?.promptability === "promptable"', panel_source)
self.assertIn("!loading()", panel_source)
self.assertIn("!recoveryLoading()", panel_source)
self.assertIn("recoverPermissionGate({ authorityToken })", panel_source)
self.assertIn("await refreshPromptability();", panel_source)
self.assertIn("Enable system gate", panel_source)
```

Use this forbidden-symbol tuple for the combined promptability panel, ShellRoot, and style sources:

```python
forbidden_symbols = (
    "<form",
    "<input",
    "<textarea",
    "<select",
    "contenteditable",
    "postJson",
    "Idempotency-Key",
    "Content-Type",
    "generateCapabilityInvocationIdempotencyKey",
    "invokeSystemProviderProbe",
    "permission-grants grant",
    "permission-grants revoke",
    "grantPermission",
    "revokePermission",
    "Approve",
    "Retry",
    "Replay",
    "/api/v1/permission-recovery/system-gate",
    "/api/v1/capability-invocations",
    "Provider selector",
    "payload editor",
    "Command history",
    "plugin_source_root",
    "source_root",
    "localStorage",
    "sessionStorage",
    "indexedDB",
    "document.cookie",
    "window.location.hash",
    "branespace_handoff",
)
```

Keep these assertions:

```python
self.assertNotIn("Authorization", panel_source)
self.assertNotIn("Authorization", shell_root_source)
self.assertNotIn("recoverPermissionGate", shell_root_source)
self.assertNotIn("PermissionRecoveryResponse", shell_root_source)
```

Expected red-state failure: the recovery imports and panel snippets do not exist.

- [ ] **Step 8: Run focused red-state verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_fixed_permission_recovery_control_boundary_has_accepted_adr tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_recovery_control_allows_only_fixed_surface tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_recovery_contract_is_bounded tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_recovery_client_is_fixed_bodyless_post tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_panel_has_only_fixed_recovery_control
```

Expected result: the ADR guard passes; the recovery surface, contract, client, and panel guards fail because implementation files and panel wiring do not exist yet.

- [ ] **Step 9: Commit the red tests**

Run:

```sh
git add tests/test_architecture.py
git commit -m "Guard web shell fixed permission recovery control"
```

---

### Task 2: Add The Bounded Recovery Contract

**Files:**
- Create: `shell/web/src/contracts/permissionRecovery.ts`
- Modify: `tests/test_architecture.py` only if the guard from Task 1 has a narrow syntax issue

- [ ] **Step 1: Create the recovery contract**

Create `shell/web/src/contracts/permissionRecovery.ts`:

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

export function parsePermissionRecoveryResponse(
  payload: unknown,
): PermissionRecoveryResponse {
  const record = requireRecord(payload, "permission recovery response");
  return {
    recoveryState: requireString(record.recovery_state, "recovery_state"),
    recoveryReason: requireString(record.recovery_reason, "recovery_reason"),
    callerPluginId: requireString(
      record.caller_plugin_id,
      "caller_plugin_id",
    ),
    capabilityName: requireString(
      record.capability_name,
      "capability_name",
    ),
    selectedProviderId: requireNullableString(
      record.selected_provider_id,
      "selected_provider_id",
    ),
    selectedRiskClass: requireNullableString(
      record.selected_risk_class,
      "selected_risk_class",
    ),
    promptability: requireString(record.promptability, "promptability"),
    promptabilityReason: requireString(
      record.promptability_reason,
      "promptability_reason",
    ),
    effectiveGrantStateBefore: requireString(
      record.effective_grant_state_before,
      "effective_grant_state_before",
    ),
    grantStatus: requireNullableString(record.grant_status, "grant_status"),
    grantedBy: requireNullableString(record.granted_by, "granted_by"),
    grantedAt: requireNullableString(record.granted_at, "granted_at"),
    alreadyGranted: requireBoolean(record.already_granted, "already_granted"),
    reactivated: requireBoolean(record.reactivated, "reactivated"),
  };
}

function requireRecord(
  value: unknown,
  fieldName: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${fieldName} must be a JSON object.`);
  }
  return value as Record<string, unknown>;
}

function requireString(value: unknown, fieldName: string): string {
  if (typeof value !== "string") {
    throw new Error(`${fieldName} must be a string.`);
  }
  return value;
}

function requireNullableString(
  value: unknown,
  fieldName: string,
): string | null {
  if (value === null) {
    return null;
  }
  return requireString(value, fieldName);
}

function requireBoolean(value: unknown, fieldName: string): boolean {
  if (typeof value !== "boolean") {
    throw new Error(`${fieldName} must be a boolean.`);
  }
  return value;
}
```

- [ ] **Step 2: Run focused contract verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_recovery_contract_is_bounded
npm --prefix shell/web run typecheck
```

Expected result: the contract guard passes and TypeScript typecheck passes.

- [ ] **Step 3: Commit the contract**

Run:

```sh
git add shell/web/src/contracts/permissionRecovery.ts tests/test_architecture.py
git commit -m "Add web shell permission recovery contract"
```

---

### Task 3: Add The Fixed Bodyless Recovery Bridge

**Files:**
- Create: `shell/web/src/bridge/permissionRecoveryClient.ts`
- Modify: `tests/test_architecture.py` only if the bridge guard from Task 1 needs a narrow syntax correction
- Reference: `shell/web/src/bridge/permissionPromptabilityClient.ts`
- Reference: `shell/web/src/bridge/apiClient.ts`

- [ ] **Step 1: Create the recovery bridge**

Create `shell/web/src/bridge/permissionRecoveryClient.ts`:

```ts
import { ApiClientError } from "./apiClient";
import {
  type PermissionRecoveryResponse,
  parsePermissionRecoveryResponse,
} from "../contracts/permissionRecovery";

const SYSTEM_GATE_RECOVERY_PATH = "/api/v1/permission-recovery/system-gate";

interface BodylessRecoveryRequestOptions {
  apiBase?: string;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

export async function recoverPermissionGate(options: {
  authorityToken: string;
  apiBase?: string;
  signal?: AbortSignal;
}): Promise<PermissionRecoveryResponse> {
  const authorityToken = requireUnpaddedHeaderValue(
    options.authorityToken,
    "authority token",
  );

  const responseJson = await postBodylessRecoveryJson(SYSTEM_GATE_RECOVERY_PATH, {
    apiBase: options.apiBase,
    signal: options.signal,
    headers: {
      Authorization: `Bearer ${authorityToken}`,
    },
  });
  return parsePermissionRecoveryResponse(responseJson);
}

async function postBodylessRecoveryJson(
  path: string,
  options: BodylessRecoveryRequestOptions = {},
): Promise<unknown> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await fetch(url, {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...options.headers,
      },
      signal: options.signal,
    });
  } catch {
    throw new ApiClientError("Unable to reach the local branespace node.", "network");
  }

  if (!response.ok) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
    );
  }

  try {
    return await response.json();
  } catch {
    throw new ApiClientError(
      "The local branespace node returned invalid JSON.",
      "invalid_json",
      response.status,
    );
  }
}

function requestUrl(path: string, apiBase = ""): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const normalizedBase = apiBase.trim().replace(/\/+$/, "");
  return `${normalizedBase}${normalizedPath}`;
}

function requireUnpaddedHeaderValue(value: string, fieldName: string): string {
  if (value.length === 0 || value !== value.trim() || /\s/.test(value)) {
    throw new Error(`${fieldName} must be an unpadded header value.`);
  }
  return value;
}
```

The private `postBodylessRecoveryJson` function is intentionally local to this bridge. Do not move it to `apiClient.ts` in ADR-059.

- [ ] **Step 2: Run focused bridge verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_recovery_control_allows_only_fixed_surface tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_recovery_client_is_fixed_bodyless_post
npm --prefix shell/web run typecheck
```

Expected result: both architecture guards pass and TypeScript typecheck passes.

- [ ] **Step 3: Commit the bridge**

Run:

```sh
git add shell/web/src/bridge/permissionRecoveryClient.ts tests/test_architecture.py
git commit -m "Add fixed web shell permission recovery bridge"
```

---

### Task 4: Add The Hidden-Until-Promptable Panel Control

**Files:**
- Modify: `shell/web/src/host/PermissionPromptabilityPanel.tsx`
- Modify: `shell/web/src/styles/layout.css`
- Modify: `tests/test_architecture.py` only if the panel guard from Task 1 has a narrow syntax issue
- Reference: `shell/web/src/host/PermissionPromptabilityPanel.tsx`
- Reference: `shell/web/src/bridge/permissionRecoveryClient.ts`

- [ ] **Step 1: Add recovery imports**

In `shell/web/src/host/PermissionPromptabilityPanel.tsx`, add:

```ts
import { recoverPermissionGate } from "../bridge/permissionRecoveryClient";
import type { PermissionRecoveryResponse } from "../contracts/permissionRecovery";
```

- [ ] **Step 2: Add recovery state and visibility gate**

Inside `PermissionPromptabilityPanel`, after the existing `loading` signal and before `readSequence`, add:

```ts
const [recoveryResult, setRecoveryResult] =
  createSignal<PermissionRecoveryResponse>();
const [recoveryError, setRecoveryError] = createSignal<string>();
const [recoveryLoading, setRecoveryLoading] = createSignal(false);
let recoverySequence = 0;
```

After `authorityAvailable`, add:

```ts
const recoveryAvailable = createMemo(
  () =>
    authorityAvailable() &&
    error() === undefined &&
    snapshot()?.promptability === "promptable" &&
    !loading() &&
    !recoveryLoading(),
);
```

In the `createEffect` branch where authority is unavailable, clear recovery state:

```ts
recoverySequence += 1;
setRecoveryResult(undefined);
setRecoveryError(undefined);
setRecoveryLoading(false);
```

- [ ] **Step 3: Add the recovery handler**

Add this function below `refreshPromptability`:

```ts
async function recoverPromptableGate() {
  if (!recoveryAvailable()) {
    return;
  }

  const authorityToken = getCommandAuthorityToken();
  if (authorityToken === undefined) {
    setRecoveryResult(undefined);
    setRecoveryError("Command authority unavailable.");
    setRecoveryLoading(false);
    return;
  }

  const sequence = recoverySequence + 1;
  recoverySequence = sequence;
  setRecoveryLoading(true);
  setRecoveryResult(undefined);
  setRecoveryError(undefined);

  try {
    const response = await recoverPermissionGate({ authorityToken });
    if (recoverySequence === sequence) {
      setRecoveryResult(response);
    }
  } catch (caught) {
    if (recoverySequence === sequence) {
      setRecoveryError(recoveryErrorMessage(caught));
    }
  } finally {
    if (recoverySequence === sequence) {
      await refreshPromptability();
      if (recoverySequence === sequence) {
        setRecoveryLoading(false);
      }
    }
  }
}
```

- [ ] **Step 4: Render the hidden recovery action and bounded result**

Replace the current snapshot `<Show>` body:

```tsx
<Show when={authorityAvailable() && !error() && snapshot()}>
  {(current) => (
    <dl class="dogfood-result" aria-live="polite">
      ...
    </dl>
  )}
</Show>
```

with a fragment that keeps the existing result rows and inserts recovery UI above them:

```tsx
<Show when={authorityAvailable() && !error() && snapshot()}>
  {(current) => (
    <>
      <Show when={recoveryAvailable()}>
        <div class="dogfood-action-row">
          <button
            class="shell-button"
            type="button"
            disabled={!recoveryAvailable()}
            onClick={() => {
              void recoverPromptableGate();
            }}
          >
            Enable system gate
          </button>
        </div>
      </Show>

      <Show when={recoveryLoading()}>
        <div class="status-message" aria-live="polite">
          Enabling system gate permission.
        </div>
      </Show>

      <Show when={recoveryError()}>
        {(message) => (
          <div
            class="status-message status-message--error"
            aria-live="polite"
            role="alert"
          >
            {message()}
          </div>
        )}
      </Show>

      <Show when={recoveryResult()}>
        {(result) => <RecoveryResult result={result()} />}
      </Show>

      <dl class="dogfood-result" aria-live="polite">
        <PromptabilityResultRow
          label="Promptability"
          value={current().promptability}
        />
        ...
        <PromptabilityResultRow
          label="Diagnostic source"
          value={current().diagnosticSource}
        />
      </dl>
    </>
  )}
</Show>
```

Keep the existing promptability rows unchanged inside the `<dl>`. Do not add route strings, direct `fetch`, `postJson`, `Idempotency-Key`, `Content-Type`, request ids, prompt ids, or retry/replay controls to the panel.

- [ ] **Step 5: Add bounded recovery result rendering**

Add this component near `PromptabilityResultRow`:

```tsx
function RecoveryResult(props: { result: PermissionRecoveryResponse }) {
  return (
    <dl class="dogfood-result permission-recovery-result" aria-live="polite">
      <PromptabilityResultRow
        label="Recovery state"
        value={props.result.recoveryState}
      />
      <PromptabilityResultRow
        label="Recovery reason"
        value={props.result.recoveryReason}
      />
      <PromptabilityResultRow
        label="Effective grant before"
        value={props.result.effectiveGrantStateBefore}
      />
      <PromptabilityResultRow
        label="Grant status"
        value={formatNullable(props.result.grantStatus)}
      />
      <PromptabilityResultRow
        label="Already granted"
        value={formatBoolean(props.result.alreadyGranted)}
      />
      <PromptabilityResultRow
        label="Reactivated"
        value={formatBoolean(props.result.reactivated)}
      />
      <PromptabilityResultRow
        label="Promptability before"
        value={props.result.promptability}
      />
    </dl>
  );
}
```

Add this error helper near `promptabilityErrorMessage`:

```ts
function recoveryErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Unable to enable the system permission gate.";
}
```

- [ ] **Step 6: Add minimal local styles**

In `shell/web/src/styles/layout.css`, add near the dogfood panel styles:

```css
.dogfood-action-row {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 20px;
  border-bottom: 1px solid var(--shell-border);
}

.permission-recovery-result {
  background: var(--shell-panel-subtle);
}
```

Inside the existing mobile media query, add:

```css
.dogfood-action-row {
  justify-content: flex-start;
}
```

- [ ] **Step 7: Run focused panel verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_recovery_control_allows_only_fixed_surface tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_panel_has_only_fixed_recovery_control
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected result: all focused Web Shell recovery guards pass, TypeScript typecheck passes, and the Web Shell build passes.

- [ ] **Step 8: Commit the panel control**

Run:

```sh
git add shell/web/src/host/PermissionPromptabilityPanel.tsx shell/web/src/styles/layout.css tests/test_architecture.py
git commit -m "Add fixed web shell permission recovery control"
```

---

### Task 5: Full Verification And Final Review

**Files:**
- Verify all changed files
- Modify only if verification reveals a real ADR-059 boundary bug

- [ ] **Step 1: Inspect the branch diff**

Run:

```sh
git status --short --branch
git log --oneline -6
git diff main...HEAD --stat
```

Expected result: the branch contains ADR-059 design and implementation-plan commits plus implementation commits from Tasks 1 through 4. The changed implementation surface is limited to `tests/test_architecture.py`, `shell/web/src/contracts/permissionRecovery.ts`, `shell/web/src/bridge/permissionRecoveryClient.ts`, `shell/web/src/host/PermissionPromptabilityPanel.tsx`, and `shell/web/src/styles/layout.css`.

- [ ] **Step 2: Run full backend verification**

Run:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Expected result: all commands pass. The historical `httpx2/_models.py:397` warning should not reappear after the raw-content test cleanup, but if it appears without a test failure, record it separately and investigate only if it comes from the current branch.

- [ ] **Step 3: Run full Web Shell verification**

Run:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected result: both commands pass.

- [ ] **Step 4: Run whitespace verification**

Run:

```sh
git diff --check
```

Expected result: no output and exit code `0`.

- [ ] **Step 5: Self-review the architectural boundary**

Run these searches:

```sh
rg -n "Idempotency-Key|Content-Type|body:|JSON.stringify|new URLSearchParams|prompt_id|request_id|retry|replay|localStorage|sessionStorage|indexedDB|document.cookie|window.location.hash|/api/v1/capability-invocations" shell/web/src/bridge/permissionRecoveryClient.ts shell/web/src/contracts/permissionRecovery.ts shell/web/src/host/PermissionPromptabilityPanel.tsx
rg -n "/api/v1/permission-recovery/system-gate" shell/web/src
rg -n "permissionRecovery|PermissionRecovery|recoverPermissionGate" shell/web/src/host/ShellRoot.tsx
```

Expected result:

- The first search returns no matches.
- The route string appears only in `shell/web/src/bridge/permissionRecoveryClient.ts`.
- `ShellRoot.tsx` has no recovery route, bridge, contract, or request-detail references.

- [ ] **Step 6: Commit verification fixes if needed**

If Step 5 exposes a real boundary bug, fix only that bug and commit:

```sh
git add tests/test_architecture.py shell/web/src/contracts/permissionRecovery.ts shell/web/src/bridge/permissionRecoveryClient.ts shell/web/src/host/PermissionPromptabilityPanel.tsx shell/web/src/styles/layout.css
git commit -m "Tighten web shell permission recovery boundary"
```

Expected result: this commit is absent when verification is clean on the first pass.

- [ ] **Step 7: Report completion**

Report:

- final branch name;
- commit list;
- verification commands and pass/fail status;
- any warning output;
- confirmation that backend code, kernel, data layer, server routes, plugins, migrations, and `ShellRoot.tsx` were not changed for ADR-059 implementation.
