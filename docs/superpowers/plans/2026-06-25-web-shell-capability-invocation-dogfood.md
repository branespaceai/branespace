# Web Shell Capability Invocation Dogfood Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-043 by adding a narrow Web Shell diagnostic control that invokes the fixed system provider probe through `POST /api/v1/capability-invocations` using the ADR-042 memory-only shell authority token.

**Architecture:** Keep this slice entirely in `shell/web` plus static architecture guards and README documentation. The shell adds one typed bridge client, one compact host component, explicit in-memory idempotency generation, and bounded result rendering. No backend route, database, plugin lifecycle, permission grant, provider routing, settings, kernel, or data-layer changes are expected.

**Tech Stack:** SolidJS, TypeScript, Vite, browser Web Crypto, Python `unittest`, ruff.

---

## File Structure

- Modify `tests/test_architecture.py`
  - Add Web Shell guard tests for narrow `Authorization`, `Idempotency-Key`, memory-only storage, and absence of generic command UI controls.
- Modify `shell/web/src/bridge/apiClient.ts`
  - Allow callers to pass additional POST headers without hard-coding `Authorization`.
- Create `shell/web/src/contracts/capabilityInvocation.ts`
  - Define and parse the bounded response shape used by the dogfood control.
- Create `shell/web/src/bridge/capabilityInvocationClient.ts`
  - Own the fixed probe invocation request, bearer header, idempotency header, and request validation.
- Create `shell/web/src/host/CapabilityInvocationDogfood.tsx`
  - Render the compact diagnostic control and generate memory-only idempotency keys per click.
- Modify `shell/web/src/host/ShellRoot.tsx`
  - Track ADR-042 bootstrap state and render the dogfood control without changing read-only status behavior.
- Modify `shell/web/src/styles/layout.css`
  - Add compact styles for the diagnostic control using the existing shell variables.
- Modify `shell/web/README.md`
  - Document the explicit CLI preparation and trusted launch smoke flow.

---

## Task 1: Add Static Boundary Tests

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing architecture tests for the Web Shell dogfood boundary**

Add these methods to `ArchitectureBoundaryTests` near `test_web_shell_authority_handoff_is_memory_only`:

```python
    def test_web_shell_capability_invocation_authorization_is_narrow(self) -> None:
        shell_src_root = PROJECT_ROOT / "shell" / "web" / "src"
        capability_client_path = (
            shell_src_root / "bridge" / "capabilityInvocationClient.ts"
        )
        api_client_path = shell_src_root / "bridge" / "apiClient.ts"
        status_client_path = shell_src_root / "bridge" / "statusClient.ts"
        handoff_client_path = shell_src_root / "bridge" / "shellAuthorityClient.ts"

        authorization_files = tuple(
            str(path.relative_to(shell_src_root))
            for path in sorted(shell_src_root.rglob("*"))
            if path.suffix in {".ts", ".tsx"}
            and "Authorization" in path.read_text(encoding="utf-8")
        )
        idempotency_files = tuple(
            str(path.relative_to(shell_src_root))
            for path in sorted(shell_src_root.rglob("*"))
            if path.suffix in {".ts", ".tsx"}
            and "Idempotency-Key" in path.read_text(encoding="utf-8")
        )

        self.assertEqual(authorization_files, ("bridge/capabilityInvocationClient.ts",))
        self.assertEqual(idempotency_files, ("bridge/capabilityInvocationClient.ts",))
        self.assertNotIn("Authorization", api_client_path.read_text(encoding="utf-8"))
        self.assertNotIn("Authorization", status_client_path.read_text(encoding="utf-8"))
        self.assertNotIn("Authorization", handoff_client_path.read_text(encoding="utf-8"))
        self.assertIn(
            '"/api/v1/capability-invocations"',
            capability_client_path.read_text(encoding="utf-8"),
        )

    def test_web_shell_capability_invocation_dogfood_is_memory_only(self) -> None:
        shell_src_root = PROJECT_ROOT / "shell" / "web" / "src"
        dogfood_path = shell_src_root / "host" / "CapabilityInvocationDogfood.tsx"
        capability_client_path = (
            shell_src_root / "bridge" / "capabilityInvocationClient.ts"
        )
        dogfood_source = dogfood_path.read_text(encoding="utf-8")
        client_source = capability_client_path.read_text(encoding="utf-8")
        combined_source = dogfood_source + client_source

        forbidden_symbols = (
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in combined_source]

        self.assertEqual(offenders, [])
        self.assertIn("getCommandAuthorityToken", dogfood_source)
        self.assertIn("crypto.randomUUID", dogfood_source)
        self.assertIn("crypto.getRandomValues", dogfood_source)
        self.assertIn("invokeSystemProviderProbe", dogfood_source)

    def test_web_shell_capability_invocation_is_fixed_probe_only(self) -> None:
        shell_src_root = PROJECT_ROOT / "shell" / "web" / "src"
        dogfood_path = shell_src_root / "host" / "CapabilityInvocationDogfood.tsx"
        capability_client_path = (
            shell_src_root / "bridge" / "capabilityInvocationClient.ts"
        )
        client_source = capability_client_path.read_text(encoding="utf-8")
        dogfood_source = dogfood_path.read_text(encoding="utf-8")
        combined_source = client_source + dogfood_source

        self.assertIn("ai.branespace.system.caller_probe", client_source)
        self.assertIn("system.provider_probe.observe", client_source)
        self.assertIn("ai.branespace.system.provider_probe.default", client_source)
        self.assertIn("payload: {}", client_source)

        forbidden_ui_symbols = (
            "<textarea",
            "<select",
            "contenteditable",
            "plugin install",
            "permission grant",
            "JSON.parse",
        )
        offenders = [symbol for symbol in forbidden_ui_symbols if symbol in combined_source]

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Run the focused tests and confirm they fail because the dogfood files do not exist yet**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_capability_invocation_authorization_is_narrow \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_capability_invocation_dogfood_is_memory_only \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_capability_invocation_is_fixed_probe_only
```

Expected: FAIL with `FileNotFoundError` for the new `capabilityInvocationClient.ts` or `CapabilityInvocationDogfood.tsx` files.

- [ ] **Step 3: Do not weaken existing route allowlists**

Inspect `test_http_surface_allows_only_explicit_mutating_routes`. Leave the allowed route map unchanged:

```python
allowed_counts = {
    ("routes/capability_invocations.py", "@router.post"): 1,
    ("routes/shell_authority_handoff.py", "@router.post"): 1,
}
```

Expected: no new mutating HTTP route is admitted by this implementation.

---

## Task 2: Add The Typed Capability Invocation Bridge

**Files:**
- Modify: `shell/web/src/bridge/apiClient.ts`
- Create: `shell/web/src/contracts/capabilityInvocation.ts`
- Create: `shell/web/src/bridge/capabilityInvocationClient.ts`

- [ ] **Step 1: Extend POST options without hard-coding authorization**

In `shell/web/src/bridge/apiClient.ts`, change `JsonPostRequestOptions` to:

```ts
export interface JsonPostRequestOptions extends JsonRequestOptions {
  body: unknown;
  headers?: Record<string, string>;
}
```

Then change the `postJson` fetch call headers to merge caller-supplied headers:

```ts
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...options.headers,
      },
```

The file must not contain the string `Authorization`.

- [ ] **Step 2: Add the bounded response contract**

Create `shell/web/src/contracts/capabilityInvocation.ts`:

```ts
export interface CapabilityInvocationEnvelopeMetadata {
  invocationId: string;
  selectedProviderId: string;
  selectedProviderPluginId: string;
  selectedCapabilityName: string;
  selectedRiskClass: string;
}

export interface CapabilityInvocationResponseData {
  invocationId: string;
  providerId: string;
  providerPluginId: string;
  capabilityName: string;
  data: Record<string, unknown>;
}

export interface CapabilityInvocationResponse {
  commandName: string;
  commandOrigin: string;
  callerPluginId: string;
  capabilityName: string;
  requestedProviderId: string | null;
  resultState: string;
  resultReason: string;
  idempotencyState: string | null;
  idempotencyReason: string | null;
  idempotencyRecordState: string | null;
  idempotencyFailureCategory: string | null;
  idempotencyFailureReason: string | null;
  invocationState: string | null;
  invocationReason: string | null;
  requestEnvelope: CapabilityInvocationEnvelopeMetadata | null;
  responseEnvelope: CapabilityInvocationResponseData | null;
  traceState: string | null;
  traceReason: string | null;
  traceEventId: string | null;
  traceEventSequence: number | null;
}

export function parseCapabilityInvocationResponse(
  payload: unknown,
): CapabilityInvocationResponse {
  const record = requireRecord(payload, "capability invocation response");
  return {
    commandName: requireString(record.command_name, "command_name"),
    commandOrigin: requireString(record.command_origin, "command_origin"),
    callerPluginId: requireString(record.caller_plugin_id, "caller_plugin_id"),
    capabilityName: requireString(record.capability_name, "capability_name"),
    requestedProviderId: requireNullableString(
      record.requested_provider_id,
      "requested_provider_id",
    ),
    resultState: requireString(record.result_state, "result_state"),
    resultReason: requireString(record.result_reason, "result_reason"),
    idempotencyState: requireNullableString(
      record.idempotency_state,
      "idempotency_state",
    ),
    idempotencyReason: requireNullableString(
      record.idempotency_reason,
      "idempotency_reason",
    ),
    idempotencyRecordState: requireNullableString(
      record.idempotency_record_state,
      "idempotency_record_state",
    ),
    idempotencyFailureCategory: requireNullableString(
      record.idempotency_failure_category,
      "idempotency_failure_category",
    ),
    idempotencyFailureReason: requireNullableString(
      record.idempotency_failure_reason,
      "idempotency_failure_reason",
    ),
    invocationState: requireNullableString(
      record.invocation_state,
      "invocation_state",
    ),
    invocationReason: requireNullableString(
      record.invocation_reason,
      "invocation_reason",
    ),
    requestEnvelope: parseNullableRequestEnvelope(record.request_envelope),
    responseEnvelope: parseNullableResponseEnvelope(record.response_envelope),
    traceState: requireNullableString(record.trace_state, "trace_state"),
    traceReason: requireNullableString(record.trace_reason, "trace_reason"),
    traceEventId: requireNullableString(record.trace_event_id, "trace_event_id"),
    traceEventSequence: requireNullableNumber(
      record.trace_event_sequence,
      "trace_event_sequence",
    ),
  };
}

function parseNullableRequestEnvelope(
  value: unknown,
): CapabilityInvocationEnvelopeMetadata | null {
  if (value === null || value === undefined) {
    return null;
  }
  const record = requireRecord(value, "request_envelope");
  return {
    invocationId: requireString(record.invocation_id, "request_envelope.invocation_id"),
    selectedProviderId: requireString(
      record.selected_provider_id,
      "request_envelope.selected_provider_id",
    ),
    selectedProviderPluginId: requireString(
      record.selected_provider_plugin_id,
      "request_envelope.selected_provider_plugin_id",
    ),
    selectedCapabilityName: requireString(
      record.selected_capability_name,
      "request_envelope.selected_capability_name",
    ),
    selectedRiskClass: requireString(
      record.selected_risk_class,
      "request_envelope.selected_risk_class",
    ),
  };
}

function parseNullableResponseEnvelope(
  value: unknown,
): CapabilityInvocationResponseData | null {
  if (value === null || value === undefined) {
    return null;
  }
  const record = requireRecord(value, "response_envelope");
  return {
    invocationId: requireString(record.invocation_id, "response_envelope.invocation_id"),
    providerId: requireString(record.provider_id, "response_envelope.provider_id"),
    providerPluginId: requireString(
      record.provider_plugin_id,
      "response_envelope.provider_plugin_id",
    ),
    capabilityName: requireString(
      record.capability_name,
      "response_envelope.capability_name",
    ),
    data: requireRecord(record.data, "response_envelope.data"),
  };
}

function requireRecord(value: unknown, fieldName: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${fieldName} must be a JSON object.`);
  }
  return value;
}

function requireString(value: unknown, fieldName: string): string {
  if (typeof value !== "string") {
    throw new Error(`${fieldName} must be a string.`);
  }
  return value;
}

function requireNullableString(value: unknown, fieldName: string): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  return requireString(value, fieldName);
}

function requireNullableNumber(value: unknown, fieldName: string): number | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== "number") {
    throw new Error(`${fieldName} must be a number.`);
  }
  return value;
}
```

- [ ] **Step 3: Add the fixed probe invocation client**

Create `shell/web/src/bridge/capabilityInvocationClient.ts`:

```ts
import { postJson } from "./apiClient";
import {
  type CapabilityInvocationResponse,
  parseCapabilityInvocationResponse,
} from "../contracts/capabilityInvocation";

const SYSTEM_CALLER_PROBE_PLUGIN_ID = "ai.branespace.system.caller_probe";
const SYSTEM_PROVIDER_PROBE_CAPABILITY = "system.provider_probe.observe";
const SYSTEM_PROVIDER_PROBE_PROVIDER_ID =
  "ai.branespace.system.provider_probe.default";

export async function invokeSystemProviderProbe(options: {
  authorityToken: string;
  idempotencyKey: string;
  apiBase?: string;
}): Promise<CapabilityInvocationResponse> {
  const authorityToken = requireUnpaddedHeaderValue(
    options.authorityToken,
    "authority token",
  );
  const idempotencyKey = requireUnpaddedHeaderValue(
    options.idempotencyKey,
    "idempotency key",
  );

  const payload = await postJson<unknown>("/api/v1/capability-invocations", {
    apiBase: options.apiBase,
    headers: {
      Authorization: `Bearer ${authorityToken}`,
      "Idempotency-Key": idempotencyKey,
    },
    body: {
      caller_plugin_id: SYSTEM_CALLER_PROBE_PLUGIN_ID,
      capability_name: SYSTEM_PROVIDER_PROBE_CAPABILITY,
      provider_id: SYSTEM_PROVIDER_PROBE_PROVIDER_ID,
      payload: {},
    },
  });
  return parseCapabilityInvocationResponse(payload);
}

function requireUnpaddedHeaderValue(value: string, fieldName: string): string {
  if (value.length === 0 || value !== value.trim() || /\s/.test(value)) {
    throw new Error(`${fieldName} must be an unpadded header value.`);
  }
  return value;
}
```

- [ ] **Step 4: Run TypeScript typecheck**

Run:

```bash
npm --prefix shell/web run typecheck
```

Expected: PASS once the bridge compiles.

---

## Task 3: Add The Compact Dogfood Control

**Files:**
- Create: `shell/web/src/host/CapabilityInvocationDogfood.tsx`
- Modify: `shell/web/src/host/ShellRoot.tsx`
- Modify: `shell/web/src/styles/layout.css`

- [ ] **Step 1: Create the host dogfood component**

Create `shell/web/src/host/CapabilityInvocationDogfood.tsx`:

```tsx
import { Show, createMemo, createSignal } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import { invokeSystemProviderProbe } from "../bridge/capabilityInvocationClient";
import type { CapabilityInvocationResponse } from "../contracts/capabilityInvocation";
import {
  type ShellAuthorityBootstrapState,
  getCommandAuthorityToken,
} from "./shellAuthority";

type ProbeState = "idle" | "running" | "succeeded" | "failed";

interface CapabilityInvocationDogfoodProps {
  authorityState: ShellAuthorityBootstrapState;
}

export function CapabilityInvocationDogfood(
  props: CapabilityInvocationDogfoodProps,
) {
  const [probeState, setProbeState] = createSignal<ProbeState>("idle");
  const [result, setResult] = createSignal<CapabilityInvocationResponse>();
  const [error, setError] = createSignal<string>();
  const authorityAvailable = createMemo(
    () => props.authorityState === "redeemed" && getCommandAuthorityToken() !== undefined,
  );
  const running = createMemo(() => probeState() === "running");

  async function invokeProbe() {
    const authorityToken = getCommandAuthorityToken();
    if (authorityToken === undefined) {
      setProbeState("failed");
      setResult(undefined);
      setError("Command authority unavailable.");
      return;
    }

    setProbeState("running");
    setResult(undefined);
    setError(undefined);

    try {
      const response = await invokeSystemProviderProbe({
        authorityToken,
        idempotencyKey: generateCapabilityInvocationIdempotencyKey(),
      });
      setResult(response);
      setProbeState("succeeded");
    } catch (caught) {
      setProbeState("failed");
      setError(invocationErrorMessage(caught));
    }
  }

  return (
    <section
      class="dogfood-panel"
      aria-labelledby="dogfood-title"
      aria-busy={running()}
    >
      <div class="dogfood-panel__header">
        <div>
          <h2 class="dogfood-title" id="dogfood-title">
            Capability probe
          </h2>
          <div class="dogfood-summary">
            <span
              class={`status-badge status-badge--${authorityAvailable() ? "pass" : "warn"}`}
            >
              {authorityAvailable() ? "Ready" : "No authority"}
            </span>
            <span>{probeStateLabel(probeState())}</span>
          </div>
        </div>
        <button
          class="shell-button"
          type="button"
          disabled={!authorityAvailable() || running()}
          onClick={() => {
            void invokeProbe();
          }}
        >
          Invoke
        </button>
      </div>

      <Show when={error()}>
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

      <Show when={!error() && result()}>
        {(snapshot) => (
          <dl class="dogfood-result" aria-live="polite">
            <div class="dogfood-result__row">
              <dt>State</dt>
              <dd>{snapshot().resultState}</dd>
            </div>
            <div class="dogfood-result__row">
              <dt>Reason</dt>
              <dd>{snapshot().resultReason}</dd>
            </div>
            <Show when={snapshot().requestEnvelope?.selectedProviderId}>
              {(providerId) => (
                <div class="dogfood-result__row">
                  <dt>Provider</dt>
                  <dd>{providerId()}</dd>
                </div>
              )}
            </Show>
            <Show when={probeValue(snapshot())}>
              {(probe) => (
                <div class="dogfood-result__row">
                  <dt>Probe</dt>
                  <dd>{probe()}</dd>
                </div>
              )}
            </Show>
            <Show when={snapshot().traceEventSequence}>
              {(sequence) => (
                <div class="dogfood-result__row">
                  <dt>Trace</dt>
                  <dd>#{sequence()}</dd>
                </div>
              )}
            </Show>
          </dl>
        )}
      </Show>
    </section>
  );
}

export function generateCapabilityInvocationIdempotencyKey(): string {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function probeValue(response: CapabilityInvocationResponse): string | undefined {
  const probe = response.responseEnvelope?.data.probe;
  return typeof probe === "string" ? probe : undefined;
}

function probeStateLabel(state: ProbeState): string {
  if (state === "running") {
    return "Running";
  }
  if (state === "succeeded") {
    return "Complete";
  }
  if (state === "failed") {
    return "Failed";
  }
  return "Idle";
}

function invocationErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Capability probe failed.";
}
```

- [ ] **Step 2: Wire bootstrap state into `ShellRoot`**

In `shell/web/src/host/ShellRoot.tsx`, add the dogfood import:

```ts
import { CapabilityInvocationDogfood } from "./CapabilityInvocationDogfood";
import {
  type ShellAuthorityBootstrapState,
  bootstrapShellAuthorityFromLocation,
} from "./shellAuthority";
```

Replace the existing shell authority import:

```ts
import { bootstrapShellAuthorityFromLocation } from "./shellAuthority";
```

with the two imports above.

Add a signal next to the existing status signals:

```ts
  const [authorityState, setAuthorityState] =
    createSignal<ShellAuthorityBootstrapState>("absent");
```

Change the `onMount` body to record the bootstrap result:

```ts
  onMount(() => {
    void bootstrapShellAuthorityFromLocation().then((result) => {
      setAuthorityState(result.state);
    });
    void refreshStatus();
  });
```

Render the dogfood control immediately after the status panel and before `SurfaceHost`:

```tsx
        <CapabilityInvocationDogfood authorityState={authorityState()} />
        <SurfaceHost />
```

- [ ] **Step 3: Add compact styles**

Append this CSS to `shell/web/src/styles/layout.css` before `.surface-host`:

```css
.dogfood-panel {
  margin-top: 18px;
  border: 1px solid var(--shell-border);
  border-radius: 8px;
  background: var(--shell-panel);
  box-shadow: var(--shell-shadow);
}

.dogfood-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--shell-border);
}

.dogfood-title {
  margin: 0;
  font-size: 0.95rem;
  font-weight: 700;
}

.dogfood-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 6px;
  color: var(--shell-muted);
  font-size: 0.88rem;
}

.dogfood-result {
  display: grid;
  margin: 0;
}

.dogfood-result__row {
  display: grid;
  grid-template-columns: minmax(120px, 0.35fr) minmax(0, 1fr);
  gap: 12px;
  min-height: 42px;
  align-items: center;
  padding: 9px 20px;
  border-bottom: 1px solid var(--shell-border);
}

.dogfood-result__row:last-child {
  border-bottom: 0;
}

.dogfood-result dt {
  color: var(--shell-muted);
  font-size: 0.82rem;
  font-weight: 700;
  text-transform: uppercase;
}

.dogfood-result dd {
  min-width: 0;
  margin: 0;
  overflow-wrap: anywhere;
}
```

In the existing mobile media query, add:

```css
  .dogfood-panel__header {
    align-items: flex-start;
    flex-direction: column;
  }

  .dogfood-result__row {
    grid-template-columns: minmax(0, 1fr);
  }
```

- [ ] **Step 4: Run focused architecture and type checks**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_capability_invocation_authorization_is_narrow \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_capability_invocation_dogfood_is_memory_only \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_capability_invocation_is_fixed_probe_only
npm --prefix shell/web run typecheck
```

Expected: PASS.

---

## Task 4: Document The Manual Dogfood Flow

**Files:**
- Modify: `shell/web/README.md`

- [ ] **Step 1: Add explicit probe preparation commands**

In `shell/web/README.md`, after the trusted launch URL paragraph, add:

````markdown
To test the capability probe control, prepare the first-party probe plugins
through the CLI before starting or restarting the Python server:

```sh
python -m branespace plugins install ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
python -m branespace plugins enable ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev"
python -m branespace plugins activate ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins

python -m branespace plugins install ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
python -m branespace plugins enable ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev"
python -m branespace plugins activate ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
```

Then open the trusted launch URL, click `Invoke` in the capability probe panel,
and inspect the result. The shell does not install, enable, activate, or grant
plugins over HTTP.
````

Ensure the nested Markdown fence renders correctly by using the existing file's
plain fenced code block style.

- [ ] **Step 2: Run Markdown and whitespace checks**

Run:

```bash
git diff --check
```

Expected: no trailing whitespace or whitespace errors.

---

## Task 5: Full Verification And Commit

**Files:**
- All files changed by Tasks 1-4.

- [ ] **Step 1: Run focused verification**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
```

Expected: all architecture tests pass and TypeScript reports no errors.

- [ ] **Step 2: Run full repository verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected:

- all Python tests pass;
- ruff lint passes;
- ruff format check passes;
- git diff whitespace check is clean.

- [ ] **Step 3: Manual smoke test**

Use a disposable or known-good development home. Prepare the provider and caller
probe plugins through CLI, start the Python server with a trusted shell URL, and
start the Vite dev server:

```bash
python -m branespace init --home "$HOME/.branespace-dev"
python -m branespace plugins install ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
python -m branespace plugins enable ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev"
python -m branespace plugins activate ai.branespace.system.provider_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
python -m branespace plugins install ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
python -m branespace plugins enable ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev"
python -m branespace plugins activate ai.branespace.system.caller_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
python -m branespace serve \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins \
  --host 127.0.0.1 \
  --port 8774 \
  --shell-url http://127.0.0.1:5173/
```

In another terminal:

```bash
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev
```

Open the printed trusted launch URL and click `Invoke` in the capability probe
panel. Expected visible result:

- authority badge shows `Ready`;
- probe state becomes `Complete`;
- result state is successful according to the HTTP command response;
- probe value is `system.provider_probe`;
- trace sequence appears when the backend records an eligible trace.

- [ ] **Step 4: Inspect durable events or traces after smoke**

Run one or both:

```bash
curl -s 'http://127.0.0.1:8774/api/v1/capability-invocations/traces?limit=20' \
  | python -m json.tool
curl -s 'http://127.0.0.1:8774/api/v1/events?limit=50' \
  | python -m json.tool
```

Expected: inspection confirms the normal capability invocation path and does
not show browser tokens or idempotency keys.

- [ ] **Step 5: Commit**

Run:

```bash
git status --short
git add -A
git commit -m "Add web shell capability invocation dogfood design"
```

Expected: one commit containing the ADR-043 implementation and no unrelated
files.

---

## Self-Review Checklist

- ADR-043's fixed probe invocation maps to Task 2's request body.
- ADR-043's memory-only authority and idempotency rules map to Task 1 guards,
  Task 2 headers, and Task 3 idempotency generation.
- ADR-043's UI non-goals map to Task 1 forbidden UI symbols and Task 3's fixed
  compact component.
- No task adds backend routes, database migrations, plugin lifecycle mutation,
  permission grant mutation, settings mutation, generic command UI, streaming,
  or response replay.
- Verification includes architecture tests, TypeScript typecheck, full Python
  tests, ruff, whitespace checks, and manual smoke.
