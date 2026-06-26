# Permission Audit Web Shell Read Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-049 by adding a read-only Web Shell permission audit panel backed by the ADR-048 HTTP read endpoint.

**Architecture:** Keep the backend unchanged except for architecture tests and ADR status. Add a browser-side TypeScript contract/parser, a read-only bridge client using the existing `fetchJson` helper, and a compact SolidJS panel rendered by `ShellRoot`. Guard that the shell display remains read-only: no command authority, no idempotency, no grant/revoke controls, no source roots, no provider/runtime behavior.

**Tech Stack:** Python unittest architecture guards, SolidJS, TypeScript, Vite, SCSS/CSS variables through existing shell CSS.

---

## File Structure

- Modify `docs/adr/ADR-049-permission-audit-web-shell-read-boundary.md`
  - Mark approved ADR as `Accepted`.
- Modify `tests/test_architecture.py`
  - Add/update architecture guards for the Web Shell permission audit contract, client, panel, and read-only boundary.
- Create `shell/web/src/contracts/permissionGrantAudit.ts`
  - Own browser-side TypeScript types and bounded parser for the ADR-048 response shape.
- Create `shell/web/src/bridge/permissionGrantAuditClient.ts`
  - Own the read-only `GET /api/v1/permission-grants/audit?limit=50` call.
- Create `shell/web/src/host/PermissionGrantAuditPanel.tsx`
  - Own the visible Web Shell audit panel.
- Modify `shell/web/src/host/ShellRoot.tsx`
  - Render the audit panel near existing status and capability probe panels.
- Modify `shell/web/src/styles/layout.css`
  - Add small audit-panel styles following existing panel and row patterns.

No backend route, app-service, kernel, data-layer, plugin, or settings files should change.

---

## Task 1: Accept ADR And Add Browser Audit Contract

**Files:**
- Modify: `docs/adr/ADR-049-permission-audit-web-shell-read-boundary.md`
- Modify: `tests/test_architecture.py`
- Create: `shell/web/src/contracts/permissionGrantAudit.ts`

- [ ] **Step 1: Mark ADR-049 accepted**

Change:

```markdown
## Status

Proposed
```

to:

```markdown
## Status

Accepted
```

- [ ] **Step 2: Add failing architecture test for the TypeScript contract**

In `tests/test_architecture.py`, add this test method inside `ArchitectureBoundaryTests`, near the existing Web Shell architecture tests:

```python
    def test_web_shell_permission_audit_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/permissionGrantAudit.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionGrantAuditResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        entry_interface_match = re.search(
            r"export interface PermissionGrantAuditEntry \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        invalid_entry_interface_match = re.search(
            r"export interface InvalidPermissionGrantAuditEntry \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )

        self.assertIsNotNone(response_interface_match)
        self.assertIsNotNone(entry_interface_match)
        self.assertIsNotNone(invalid_entry_interface_match)
        assert response_interface_match is not None
        assert entry_interface_match is not None
        assert invalid_entry_interface_match is not None

        def field_names(body: str) -> frozenset[str]:
            return frozenset(
                re.findall(
                    r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\??\s*:",
                    body,
                    flags=re.MULTILINE,
                )
            )

        self.assertEqual(
            field_names(response_interface_match.group("body")),
            frozenset(
                {
                    "appHome",
                    "databaseError",
                    "afterSequence",
                    "limit",
                    "callerPluginId",
                    "capabilityName",
                    "returnedCount",
                    "invalidEntryCount",
                    "entries",
                    "invalidEntries",
                }
            ),
        )
        self.assertEqual(
            field_names(entry_interface_match.group("body")),
            frozenset(
                {
                    "sequence",
                    "eventId",
                    "actorId",
                    "source",
                    "createdAt",
                    "action",
                    "callerPluginId",
                    "capabilityName",
                    "riskClass",
                }
            ),
        )
        self.assertEqual(
            field_names(invalid_entry_interface_match.group("body")),
            frozenset(
                {
                    "sequence",
                    "eventId",
                    "createdAt",
                    "eventType",
                    "error",
                }
            ),
        )
        self.assertIn("parsePermissionGrantAuditResponse", contract_source)
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler",
            "module",
            "source_root",
            "plugin_source_root",
            "Traceback",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])
```

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_audit_contract_is_bounded
```

Expected: FAIL because `shell/web/src/contracts/permissionGrantAudit.ts` does not exist.

- [ ] **Step 3: Create the TypeScript audit contract**

Create `shell/web/src/contracts/permissionGrantAudit.ts` with this content:

```typescript
export interface PermissionGrantAuditEntry {
  sequence: number;
  eventId: string;
  actorId: string | null;
  source: string;
  createdAt: string;
  action: string;
  callerPluginId: string;
  capabilityName: string;
  riskClass: string;
}

export interface InvalidPermissionGrantAuditEntry {
  sequence: number;
  eventId: string;
  createdAt: string;
  eventType: string;
  error: string;
}

export interface PermissionGrantAuditResponse {
  appHome: string;
  databaseError: string | null;
  afterSequence: number;
  limit: number;
  callerPluginId: string | null;
  capabilityName: string | null;
  returnedCount: number;
  invalidEntryCount: number;
  entries: PermissionGrantAuditEntry[];
  invalidEntries: InvalidPermissionGrantAuditEntry[];
}

export function parsePermissionGrantAuditResponse(
  payload: unknown,
): PermissionGrantAuditResponse {
  const record = requireRecord(payload, "permission grant audit response");
  return {
    appHome: requireString(record.app_home, "app_home"),
    databaseError: requireNullableString(record.database_error, "database_error"),
    afterSequence: requireNumber(record.after_sequence, "after_sequence"),
    limit: requireNumber(record.limit, "limit"),
    callerPluginId: requireNullableString(
      record.caller_plugin_id,
      "caller_plugin_id",
    ),
    capabilityName: requireNullableString(
      record.capability_name,
      "capability_name",
    ),
    returnedCount: requireNumber(record.returned_count, "returned_count"),
    invalidEntryCount: requireNumber(
      record.invalid_entry_count,
      "invalid_entry_count",
    ),
    entries: requireArray(record.entries, "entries").map((entry) =>
      parsePermissionGrantAuditEntry(entry),
    ),
    invalidEntries: requireArray(record.invalid_entries, "invalid_entries").map(
      (entry) => parseInvalidPermissionGrantAuditEntry(entry),
    ),
  };
}

function parsePermissionGrantAuditEntry(
  value: unknown,
): PermissionGrantAuditEntry {
  const record = requireRecord(value, "permission grant audit entry");
  return {
    sequence: requireNumber(record.sequence, "entries.sequence"),
    eventId: requireString(record.event_id, "entries.event_id"),
    actorId: requireNullableString(record.actor_id, "entries.actor_id"),
    source: requireString(record.source, "entries.source"),
    createdAt: requireString(record.created_at, "entries.created_at"),
    action: requireString(record.action, "entries.action"),
    callerPluginId: requireString(
      record.caller_plugin_id,
      "entries.caller_plugin_id",
    ),
    capabilityName: requireString(
      record.capability_name,
      "entries.capability_name",
    ),
    riskClass: requireString(record.risk_class, "entries.risk_class"),
  };
}

function parseInvalidPermissionGrantAuditEntry(
  value: unknown,
): InvalidPermissionGrantAuditEntry {
  const record = requireRecord(value, "invalid permission grant audit entry");
  return {
    sequence: requireNumber(record.sequence, "invalid_entries.sequence"),
    eventId: requireString(record.event_id, "invalid_entries.event_id"),
    createdAt: requireString(record.created_at, "invalid_entries.created_at"),
    eventType: requireString(record.event_type, "invalid_entries.event_type"),
    error: requireString(record.error, "invalid_entries.error"),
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
  if (value === null || value === undefined) {
    return null;
  }
  return requireString(value, fieldName);
}

function requireNumber(value: unknown, fieldName: string): number {
  if (typeof value !== "number") {
    throw new Error(`${fieldName} must be a number.`);
  }
  return value;
}

function requireArray(value: unknown, fieldName: string): unknown[] {
  if (!Array.isArray(value)) {
    throw new Error(`${fieldName} must be an array.`);
  }
  return value;
}
```

- [ ] **Step 4: Verify Task 1**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_audit_contract_is_bounded
npm --prefix shell/web run typecheck
```

Expected: both pass.

- [ ] **Step 5: Commit Task 1**

Run:

```sh
git add -A
git commit -m "Add Web Shell permission audit contract"
```

---

## Task 2: Add Read-Only Shell Audit Client

**Files:**
- Modify: `tests/test_architecture.py`
- Create: `shell/web/src/bridge/permissionGrantAuditClient.ts`

- [ ] **Step 1: Add failing architecture test for the read-only bridge**

In `tests/test_architecture.py`, add this method inside `ArchitectureBoundaryTests`, near the other Web Shell tests:

```python
    def test_web_shell_permission_audit_client_is_read_only(self) -> None:
        sources = shell_web_source_map()
        audit_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-grants/audit",
        )

        self.assertEqual(audit_route_files, ("bridge/permissionGrantAuditClient.ts",))

        client_source = shell_web_required_source(
            sources,
            "bridge/permissionGrantAuditClient.ts",
        )
        self.assertIn("fetchJson", client_source)
        self.assertIn("parsePermissionGrantAuditResponse", client_source)
        self.assertIn('new URLSearchParams({ limit: "50" })', client_source)
        self.assertNotIn("postJson", client_source)
        forbidden_symbols = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "branespace_handoff",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "caller_plugin_id",
            "capability_name",
            "after_sequence",
            "body:",
            "method:",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in client_source]

        self.assertEqual(offenders, [])
```

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_audit_client_is_read_only
```

Expected: FAIL because `permissionGrantAuditClient.ts` does not exist.

- [ ] **Step 2: Create the read-only bridge client**

Create `shell/web/src/bridge/permissionGrantAuditClient.ts` with this content:

```typescript
import { fetchJson } from "./apiClient";
import {
  type PermissionGrantAuditResponse,
  parsePermissionGrantAuditResponse,
} from "../contracts/permissionGrantAudit";

export async function fetchPermissionGrantAudit(options: {
  apiBase?: string;
  signal?: AbortSignal;
} = {}): Promise<PermissionGrantAuditResponse> {
  const query = new URLSearchParams({ limit: "50" });
  const payload = await fetchJson<unknown>(
    `/api/v1/permission-grants/audit?${query.toString()}`,
    {
      apiBase: options.apiBase,
      signal: options.signal,
    },
  );
  return parsePermissionGrantAuditResponse(payload);
}
```

- [ ] **Step 3: Verify Task 2**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_audit_client_is_read_only
npm --prefix shell/web run typecheck
```

Expected: both pass.

- [ ] **Step 4: Commit Task 2**

Run:

```sh
git add -A
git commit -m "Add Web Shell permission audit client"
```

---

## Task 3: Add Permission Audit Panel

**Files:**
- Modify: `tests/test_architecture.py`
- Create: `shell/web/src/host/PermissionGrantAuditPanel.tsx`
- Modify: `shell/web/src/host/ShellRoot.tsx`
- Modify: `shell/web/src/styles/layout.css`

- [ ] **Step 1: Add failing architecture test for the visible read-only panel**

In `tests/test_architecture.py`, add this method inside `ArchitectureBoundaryTests`:

```python
    def test_web_shell_permission_audit_panel_is_read_only(self) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/PermissionGrantAuditPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/layout.css")
        audit_sources = (
            shell_web_required_source(sources, "bridge/permissionGrantAuditClient.ts")
            + shell_web_required_source(sources, "contracts/permissionGrantAudit.ts")
            + panel_source
        )

        self.assertIn("PermissionGrantAuditPanel", shell_root_source)
        self.assertIn("fetchPermissionGrantAudit", panel_source)
        self.assertIn("Permission audit", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn("permission-audit-panel", style_source)
        self.assertIn("permission-audit-entry", style_source)

        forbidden_symbols = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "postJson",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve",
            "Prompt",
            "Provider selector",
            "payload editor",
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
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in audit_sources]

        self.assertEqual(offenders, [])
```

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_audit_panel_is_read_only
```

Expected: FAIL because `PermissionGrantAuditPanel.tsx` does not exist and `ShellRoot` does not render it.

- [ ] **Step 2: Create the panel component**

Create `shell/web/src/host/PermissionGrantAuditPanel.tsx` with this content:

```tsx
import { For, Show, createSignal, onMount } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import { fetchPermissionGrantAudit } from "../bridge/permissionGrantAuditClient";
import type {
  InvalidPermissionGrantAuditEntry,
  PermissionGrantAuditEntry,
  PermissionGrantAuditResponse,
} from "../contracts/permissionGrantAudit";

export function PermissionGrantAuditPanel() {
  const [snapshot, setSnapshot] = createSignal<PermissionGrantAuditResponse>();
  const [error, setError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);

  async function refreshAudit() {
    setLoading(true);
    setError(undefined);

    try {
      setSnapshot(await fetchPermissionGrantAudit());
    } catch (caught) {
      setSnapshot(undefined);
      setError(permissionAuditErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  onMount(() => {
    void refreshAudit();
  });

  return (
    <section
      class="dogfood-panel permission-audit-panel"
      aria-labelledby="permission-audit-title"
      aria-busy={loading()}
    >
      <div class="dogfood-panel__header">
        <div>
          <h2 class="dogfood-title" id="permission-audit-title">
            Permission audit
          </h2>
          <div class="dogfood-summary">
            <span class="status-badge status-badge--pass">Read only</span>
            <span>{permissionAuditSummary(snapshot(), loading())}</span>
          </div>
        </div>
        <button
          class="shell-button"
          type="button"
          disabled={loading()}
          onClick={() => {
            void refreshAudit();
          }}
        >
          Refresh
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

      <Show when={!error() && loading() && !snapshot()}>
        <div class="status-message" aria-live="polite">
          Reading permission audit.
        </div>
      </Show>

      <Show when={!error() && snapshot()}>
        {(audit) => (
          <>
            <Show when={audit().databaseError}>
              {(databaseError) => (
                <div class="status-message" aria-live="polite">
                  Database diagnostic: {databaseError()}
                </div>
              )}
            </Show>

            <Show
              when={
                audit().entries.length > 0 || audit().invalidEntries.length > 0
              }
              fallback={
                <div class="status-message" aria-live="polite">
                  No permission audit entries.
                </div>
              }
            >
              <div class="permission-audit-list" aria-live="polite">
                <For each={audit().entries}>
                  {(entry) => <PermissionAuditEntryRow entry={entry} />}
                </For>
                <For each={audit().invalidEntries}>
                  {(entry) => <InvalidPermissionAuditEntryRow entry={entry} />}
                </For>
              </div>
            </Show>
          </>
        )}
      </Show>
    </section>
  );
}

function PermissionAuditEntryRow(props: {
  entry: PermissionGrantAuditEntry;
}) {
  return (
    <article class="permission-audit-entry">
      <div class="permission-audit-entry__header">
        <span>#{props.entry.sequence}</span>
        <span>{props.entry.action}</span>
        <span>{props.entry.riskClass}</span>
      </div>
      <dl class="permission-audit-entry__details">
        <div>
          <dt>Caller</dt>
          <dd>{props.entry.callerPluginId}</dd>
        </div>
        <div>
          <dt>Capability</dt>
          <dd>{props.entry.capabilityName}</dd>
        </div>
        <div>
          <dt>Actor</dt>
          <dd>{props.entry.actorId ?? "system"}</dd>
        </div>
        <div>
          <dt>Created</dt>
          <dd>{props.entry.createdAt}</dd>
        </div>
      </dl>
    </article>
  );
}

function InvalidPermissionAuditEntryRow(props: {
  entry: InvalidPermissionGrantAuditEntry;
}) {
  return (
    <article class="permission-audit-entry permission-audit-entry--invalid">
      <div class="permission-audit-entry__header">
        <span>#{props.entry.sequence}</span>
        <span>invalid</span>
        <span>{props.entry.eventType}</span>
      </div>
      <dl class="permission-audit-entry__details">
        <div>
          <dt>Created</dt>
          <dd>{props.entry.createdAt}</dd>
        </div>
        <div>
          <dt>Error</dt>
          <dd>{props.entry.error}</dd>
        </div>
      </dl>
    </article>
  );
}

function permissionAuditSummary(
  snapshot: PermissionGrantAuditResponse | undefined,
  loading: boolean,
): string {
  if (loading && snapshot === undefined) {
    return "Checking";
  }
  if (snapshot === undefined) {
    return "Not loaded";
  }
  if (snapshot.invalidEntryCount > 0) {
    return `${snapshot.returnedCount} returned, ${snapshot.invalidEntryCount} invalid`;
  }
  return `${snapshot.returnedCount} returned`;
}

function permissionAuditErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Unable to read permission audit.";
}
```

- [ ] **Step 3: Render the panel from `ShellRoot`**

Modify `shell/web/src/host/ShellRoot.tsx`.

Add import:

```tsx
import { PermissionGrantAuditPanel } from "./PermissionGrantAuditPanel";
```

Render the panel after `CapabilityInvocationDogfood`:

```tsx
        <CapabilityInvocationDogfood authorityState={authorityState()} />
        <PermissionGrantAuditPanel />
        <SurfaceHost />
        <OverlayHost />
```

- [ ] **Step 4: Add audit panel styles**

Append to `shell/web/src/styles/layout.css` before `.surface-host`:

```css
.permission-audit-list {
  display: grid;
}

.permission-audit-entry {
  display: grid;
  gap: 8px;
  padding: 12px 20px;
  border-bottom: 1px solid var(--shell-border);
}

.permission-audit-entry:last-child {
  border-bottom: 0;
}

.permission-audit-entry--invalid {
  background: var(--shell-warn-bg);
}

.permission-audit-entry__header {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  font-size: 0.86rem;
  font-weight: 700;
}

.permission-audit-entry__details {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin: 0;
}

.permission-audit-entry__details div {
  min-width: 0;
}

.permission-audit-entry__details dt {
  color: var(--shell-muted);
  font-size: 0.74rem;
  font-weight: 700;
  text-transform: uppercase;
}

.permission-audit-entry__details dd {
  min-width: 0;
  margin: 3px 0 0;
  overflow-wrap: anywhere;
  font-size: 0.86rem;
}
```

Inside the existing `@media (max-width: 720px)` block, add:

```css
  .permission-audit-entry__details {
    grid-template-columns: minmax(0, 1fr);
  }
```

- [ ] **Step 5: Verify Task 3**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_audit_panel_is_read_only
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected: all pass.

- [ ] **Step 6: Commit Task 3**

Run:

```sh
git add -A
git commit -m "Add Web Shell permission audit panel"
```

---

## Task 4: Migrate ADR-048 Web Shell Guard For ADR-049

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Replace the old no-Web-Shell audit assertion**

Find `test_permission_grant_audit_http_route_is_read_only_and_no_web_shell_surface`.

Rename it to:

```python
    def test_permission_grant_audit_http_route_is_read_only(
        self,
    ) -> None:
```

Remove these local variables and the loop that fails on shell audit references:

```python
        shell_sources = shell_web_source_map()
        audit_surface_symbols = (
            "permission-grants/audit",
            "permission grant audit",
            "grant audit",
            "revoke audit",
        )
```

Remove:

```python
        for symbol in audit_surface_symbols:
            for relative_path in shell_web_files_containing_case_insensitive(
                shell_sources,
                symbol,
            ):
                self.fail(f"{relative_path} references {symbol}")
```

Keep the HTTP route checks unchanged:

```python
        self.assertEqual(audit_route_files, ("permissions.py",))
        self.assertEqual(permission_audit_route_method_count(permission_route_source, "get"), 1)
        for method in forbidden_audit_methods:
            self.assertEqual(
                permission_audit_route_method_count(permission_route_source, method),
                0,
            )
        self.assertEqual(
            permission_audit_mutation_route_registration_count(permission_route_source),
            0,
        )
        self.assertEqual(
            text_symbol_references(
                permission_route_path,
                forbidden_permission_route_symbols,
            ),
            (),
        )
```

- [ ] **Step 2: Add shell-wide read-only audit display guard**

Add this method inside `ArchitectureBoundaryTests`, near the other Web Shell guards:

```python
    def test_web_shell_permission_audit_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        audit_allowed_files = (
            "bridge/permissionGrantAuditClient.ts",
            "contracts/permissionGrantAudit.ts",
            "host/PermissionGrantAuditPanel.tsx",
            "host/ShellRoot.tsx",
            "styles/layout.css",
        )
        audit_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-grants/audit",
        )
        audit_phrase_files = shell_web_files_containing_case_insensitive(
            sources,
            "Permission audit",
        )
        route_offenders = tuple(
            relative_path
            for relative_path in audit_route_files
            if relative_path != "bridge/permissionGrantAuditClient.ts"
        )
        phrase_offenders = tuple(
            relative_path
            for relative_path in audit_phrase_files
            if relative_path not in audit_allowed_files
        )

        self.assertEqual(audit_route_files, ("bridge/permissionGrantAuditClient.ts",))
        self.assertEqual(route_offenders, ())
        self.assertEqual(phrase_offenders, ())

        audit_sources = "".join(
            sources[relative_path]
            for relative_path in audit_allowed_files
            if relative_path in sources
        )
        forbidden_symbols = (
            "@router.post",
            "@router.put",
            "@router.patch",
            "@router.delete",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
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
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in audit_sources]

        self.assertEqual(offenders, [])
```

- [ ] **Step 3: Verify Task 4**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
```

Expected: both pass.

- [ ] **Step 4: Commit Task 4**

Run:

```sh
git add -A
git commit -m "Guard Web Shell permission audit read boundary"
```

---

## Task 5: Focused Verification And Smoke Checks

**Files:**
- No code changes expected unless verification exposes a defect.

- [ ] **Step 1: Run focused ADR-049 verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected:

- architecture tests pass;
- TypeScript typecheck passes;
- Vite build passes.

- [ ] **Step 2: Run full verification before completion**

Run:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

The recurring HTTP test warning may appear:

```text
httpx2/_models.py:397: DeprecationWarning: Use 'content=<...>' to upload raw bytes/text content.
```

Treat it as non-blocking only when the unit test command exits successfully.

- [ ] **Step 3: Inspect final diff**

Run:

```sh
git status --short --branch
git diff --stat
git diff -- docs/adr/ADR-049-permission-audit-web-shell-read-boundary.md shell/web/src tests/test_architecture.py
```

Confirm:

- ADR-049 is `Accepted`.
- No Python backend files changed except `tests/test_architecture.py`.
- The Web Shell audit client calls exactly `/api/v1/permission-grants/audit?limit=50`.
- The Web Shell audit client uses `fetchJson`, not `postJson`.
- No audit code references `Authorization`, `Idempotency-Key`, command authority, shell handoff, idempotency generators, source roots, plugin source roots, provider invocation, or plugin runtime.
- No grant/revoke controls were added.
- No background polling or automatic refresh was added.
- No JavaScript test runner or dependency was added.

- [ ] **Step 4: Optional local browser smoke test**

If time permits, run the shell build or dev server and visually verify the panel:

```sh
npm --prefix shell/web run build
```

If a local server is already part of the active manual verification flow, open the Web Shell and confirm:

- the panel appears below the capability probe;
- `Refresh` re-reads the audit endpoint;
- empty, database diagnostic, loaded, and error states are bounded;
- no grant/revoke or source-root controls are visible.

Do not start new backend processes or leave long-running sessions active unless the user asks for an interactive smoke test.

- [ ] **Step 5: Commit verification fixes only if needed**

If verification required fixes, commit them:

```sh
git add -A
git commit -m "Complete Web Shell permission audit read boundary"
```

If no files changed during verification, do not create an empty commit.

---

## Completion Report

Report:

- branch name;
- latest commit hash;
- focused and full verification results;
- whether the known `httpx2` warning appeared;
- whether manual browser smoke testing was run;
- confirmation that the worktree is clean;
- concise summary of the panel and preserved non-goals.
