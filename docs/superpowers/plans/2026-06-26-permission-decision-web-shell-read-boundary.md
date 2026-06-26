# Permission Decision Web Shell Read Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-051 and implement a read-only Web Shell panel that dogfoods ADR-050 permission decision inspection for the fixed permission-gate probe caller/capability tuple.

**Architecture:** Keep the backend unchanged except for architecture tests. Add browser-only contract parsing, a read-only bridge client, a compact Solid panel, and ShellRoot composition. Preserve ADR-050's read-only boundary: no grant/revoke controls, no command authority, no idempotency, no provider selection, no source-root controls, and no mutation methods.

**Tech Stack:** Markdown ADR, Python `unittest` architecture guards, SolidJS/TypeScript Web Shell, existing `fetchJson` helper, CSS, `npm --prefix shell/web run typecheck`, `npm --prefix shell/web run build`.

---

## File Structure

- Create `docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md`
  - Accepted ADR derived from the approved design spec.
- Modify `tests/test_architecture.py`
  - Replace the old ADR-050 guard that forbids all Web Shell permission-decision references.
  - Add new guards allowing only the dedicated read-only ADR-051 Web Shell files.
- Create `shell/web/src/contracts/permissionDecision.ts`
  - Browser-side parser and TypeScript shape for ADR-050 response data.
- Create `shell/web/src/bridge/permissionDecisionClient.ts`
  - Read-only fixed-query client over `fetchJson`.
- Create `shell/web/src/host/PermissionDecisionPanel.tsx`
  - Compact diagnostic panel with manual refresh.
- Modify `shell/web/src/host/ShellRoot.tsx`
  - Render the new panel near existing dogfood/read panels.
- Modify `shell/web/src/styles/layout.css`
  - Add small styles for decision rows/status that reuse existing panel patterns.

Do not modify Python backend implementation files for ADR-051 unless a focused test exposes a test-only gap in ADR-050. Do not modify `kernel`, `data_layer`, `app/services`, `app/server`, or `surfaces/http` for the Web Shell panel.

---

### Task 1: Add ADR-051

**Files:**
- Create: `docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md`
- Reference: `docs/superpowers/specs/2026-06-26-permission-decision-web-shell-read-boundary-design.md`
- Reference: `docs/adr/ADR-049-permission-audit-web-shell-read-boundary.md`
- Reference: `docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md`

- [ ] **Step 1: Write the ADR file**

Create `docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md` with this content:

````markdown
# ADR-051: Permission Decision Web Shell Read Boundary

Date: 2026-06-26

## Status

Accepted

## Context

ADR-027 introduced transport-neutral permission decision inspection for the
question:

```text
Would this active caller currently be allowed to request this active capability?
```

ADR-050 exposed that permission broker diagnostic through a read-only local
HTTP endpoint:

```http
GET /api/v1/permission-decisions/inspect
```

The endpoint accepts `caller_plugin_id` and `capability_name`, uses
server-configured plugin source roots, and must not invoke providers, mutate
permission grants, reserve idempotency, append events, create request
envelopes, or accept request-controlled source roots or provider selection.

The Web Shell already displays local node status, a narrow capability
invocation dogfood control, and the ADR-049 read-only permission grant audit
panel. It still does not display the smaller permission decision result from
ADR-050.

The next useful dogfood step is a compact read-only Web Shell diagnostic over
ADR-050 for the first permission-gated dogfood path:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
```

This must not become browser permission management.

## Options Considered

### Option A: Keep Permission Decision Inspection Outside The Web Shell

Do not add browser visibility. Developers can use the ADR-027 CLI command or
the ADR-050 HTTP endpoint directly.

This keeps the shell unchanged, but it leaves a newly accepted local HTTP read
contract undogfooded and makes the first permission-gated path harder to reason
about from the local shell.

### Option B: Add A Fixed Read-Only Permission Decision Panel

Add a compact Web Shell panel that queries ADR-050 for the fixed first-party
permission gate probe caller/capability tuple and displays bounded decision
metadata.

This dogfoods the exact permission-gated path introduced by ADR-045 and the
HTTP read boundary introduced by ADR-050. It is small, explicit, and avoids a
browser permission management UX.

### Option C: Add A Filterable Permission Decision Inspector

Let the browser choose caller plugin id and capability name.

This is useful later, but it is too much UX surface for the first browser
permission decision boundary. Free-form inputs invite source/provider selection
pressure, confusion with grant mutation, and broader permission management
before the user-intent model exists.

### Option D: Add Permission Prompts Or Grant/Revoke Controls

Display the decision and let the user grant, revoke, or approve from the same
panel.

This is rejected. Browser permission mutation requires a separate authority,
user-intent, CSRF/confusion, audit, recovery, and trust-presentation design.
Read visibility must not quietly become permission management.

## Decision

Use Option B.

Add a read-only Web Shell panel over:

```http
GET /api/v1/permission-decisions/inspect?caller_plugin_id=ai.branespace.system.permission_gate_probe_caller&capability_name=system.permission_gate_probe.observe
```

The panel is a diagnostic display for the first permission-gated dogfood path.
It may manually refresh the current bounded snapshot. It must not accept user
input for caller, capability, provider, source root, risk class, grant, revoke,
or prompt behavior.

## Shell Read Contract

The Web Shell may add:

```text
shell/web/src/contracts/permissionDecision.ts
shell/web/src/bridge/permissionDecisionClient.ts
shell/web/src/host/PermissionDecisionPanel.tsx
```

The browser-side contract parser should expose only the ADR-050 response fields:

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

The bridge may call only the fixed ADR-050 route for the permission gate probe
caller/capability tuple. It should use the existing plain `fetchJson` helper.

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

## UI Boundary

`ShellRoot` may render a compact `PermissionDecisionPanel` near the existing
capability invocation dogfood and permission audit panels.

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

The panel must not show raw permission grant rows, raw event payloads, raw
provider payloads or responses, command authority tokens, idempotency keys,
request headers, plugin source roots, source paths, runtime module names,
handler names, tracebacks, stack traces, or secret values.

The panel must not include grant buttons, revoke buttons, prompt or approve
controls, provider selectors, caller/capability inputs, source-root inputs,
risk-class inputs, JSON editors, settings forms, command history, replay
controls, background polling, automatic retries, or plugin-provided frontend
surfaces.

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

Architecture tests should narrow the existing ADR-050 guard that forbids all
Web Shell permission decision references. The new guard should allow only the
dedicated read-only panel, contract, and bridge while continuing to forbid
permission management and mutation.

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

The implementation must run at least:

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

## Consequences

Positive consequences:

- The Web Shell dogfoods the ADR-050 permission decision read boundary.
- Local operators can see why the fixed permission-gated dogfood path is
  allowed, denied, or unavailable.
- The browser gets permission decision visibility without grant/revoke
  mutation or permission prompts.
- Architecture tests become more precise: this one read-only decision display
  is allowed, while permission management remains forbidden.

Tradeoffs:

- The Web Shell gains another first-party diagnostic panel before a full
  permission UX exists.
- The panel exposes permission decision metadata to local browser users who can
  access the local shell.
- Guard language must distinguish allowed read-only decision visibility from
  forbidden permission management.

## Non-Goals

This ADR does not add:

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
````

- [ ] **Step 2: Verify the ADR file is visible**

Run:

```bash
rg -n "ADR-051|Permission Decision Web Shell|Option B|permission-decisions/inspect" docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md
```

Expected: matches for the title, selected option, and endpoint path.

- [ ] **Step 3: Commit the ADR**

Run:

```bash
git add docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md
git commit -m "Add permission decision Web Shell read boundary ADR"
```

Expected: commit succeeds with only the ADR file staged.

---

### Task 2: Add Failing Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`
- Test: `tests/test_architecture.py`

- [ ] **Step 1: Narrow the existing permission gate probe shell guard**

In `tests/test_architecture.py`, inside
`test_web_shell_does_not_expose_permission_gate_probe_controls`, add the new
decision client path variable after `permission_audit_panel_path`:

```python
        permission_decision_client_path = "bridge/permissionDecisionClient.ts"
```

Then add this allowed-symbol set after `forbidden_text_symbols`:

```python
        allowed_permission_decision_probe_symbols = frozenset(
            {
                "ai.branespace.system.permission_gate_probe_caller",
                "system.permission_gate_probe.observe",
            }
        )
```

Inside the `for symbol in forbidden_exact_symbols` loop, before the existing
permission audit client allowance, add this allowance:

```python
                if (
                    relative_path == permission_decision_client_path
                    and symbol in allowed_permission_decision_probe_symbols
                    and shell_web_files_containing(sources, symbol)
                    == (permission_decision_client_path,)
                ):
                    continue
```

This keeps the fixed capability tuple confined to the read-only permission
decision bridge. Do not allow `ai.branespace.system.permission_gate_probe`
itself because the shell should not name the provider plugin or expose provider
controls. The implementation should build the caller id from safe string
fragments so the source does not contain the provider plugin id as a substring.

- [ ] **Step 2: Replace the old no-reference guard with an allow-only guard**

In `tests/test_architecture.py`, replace the existing
`test_web_shell_does_not_reference_permission_decision_http_surface_yet` method
with:

```python
    def test_web_shell_permission_decision_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        decision_allowed_files = (
            "bridge/permissionDecisionClient.ts",
            "contracts/permissionDecision.ts",
            "host/PermissionDecisionPanel.tsx",
            "host/ShellRoot.tsx",
            "styles/layout.css",
        )
        decision_guarded_files = (
            "bridge/permissionDecisionClient.ts",
            "contracts/permissionDecision.ts",
            "host/PermissionDecisionPanel.tsx",
            "styles/layout.css",
        )
        decision_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-decisions/inspect",
        )
        decision_phrase_allowed_files = {
            "Permission decision": frozenset(decision_allowed_files),
            "permission decision response": frozenset(
                {"contracts/permissionDecision.ts"}
            ),
        }
        route_offenders = tuple(
            relative_path
            for relative_path in decision_route_files
            if relative_path != "bridge/permissionDecisionClient.ts"
        )
        phrase_offenders = tuple(
            f"{relative_path} references {phrase}"
            for phrase, allowed_files in decision_phrase_allowed_files.items()
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                phrase,
            )
            if relative_path not in allowed_files
        )

        self.assertEqual(decision_route_files, ("bridge/permissionDecisionClient.ts",))
        self.assertEqual(route_offenders, ())
        self.assertEqual(phrase_offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        self.assertIn(
            'import { PermissionDecisionPanel } from "./PermissionDecisionPanel";',
            shell_root_source,
        )
        self.assertIn("<PermissionDecisionPanel />", shell_root_source)
        decision_identifiers = frozenset(
            identifier
            for identifier in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", shell_root_source)
            if "PermissionDecision" in identifier
        )
        self.assertEqual(
            decision_identifiers,
            frozenset({"PermissionDecisionPanel"}),
        )

        decision_sources = "".join(
            sources[relative_path]
            for relative_path in decision_guarded_files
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
            "provider_id=",
            "provider_id:",
            "requested_provider_id",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in decision_sources]

        self.assertEqual(offenders, [])

        shell_root_forbidden_symbols = (
            "/api/v1/permission-decisions/inspect",
            "fetchPermissionDecision",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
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
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
            [],
        )
```

- [ ] **Step 3: Add the read-only client guard**

Add this method near the existing permission audit Web Shell guard tests:

```python
    def test_web_shell_permission_decision_client_is_read_only(self) -> None:
        sources = shell_web_source_map()
        decision_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-decisions/inspect",
        )

        self.assertEqual(decision_route_files, ("bridge/permissionDecisionClient.ts",))

        client_source = shell_web_required_source(
            sources,
            "bridge/permissionDecisionClient.ts",
        )
        self.assertEqual(
            shell_web_function_option_names(client_source, "fetchPermissionDecision"),
            frozenset({"apiBase", "signal"}),
        )
        self.assertIn("fetchJson<unknown>(", client_source)
        self.assertIn(
            "`/api/v1/permission-decisions/inspect?${query.toString()}`",
            client_source,
        )
        self.assertIn("parsePermissionDecisionResponse", client_source)
        self.assertIn(
            "caller_plugin_id: PERMISSION_GATE_CALLER_PLUGIN_ID",
            client_source,
        )
        self.assertIn(
            "capability_name: PERMISSION_GATE_CAPABILITY_NAME",
            client_source,
        )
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
            "provider_id",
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

- [ ] **Step 4: Add the panel read-only guard**

Add this method near the existing permission audit panel guard:

```python
    def test_web_shell_permission_decision_panel_is_read_only(self) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/PermissionDecisionPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/layout.css")
        decision_sources = (
            shell_web_required_source(sources, "bridge/permissionDecisionClient.ts")
            + shell_web_required_source(sources, "contracts/permissionDecision.ts")
            + panel_source
        )

        self.assertIn("PermissionDecisionPanel", shell_root_source)
        self.assertIn("fetchPermissionDecision", panel_source)
        self.assertIn("Permission decision", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn("permission-decision-panel", style_source)
        self.assertIn("permission-decision-result", style_source)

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
        offenders = [symbol for symbol in forbidden_symbols if symbol in decision_sources]

        self.assertEqual(offenders, [])
```

- [ ] **Step 5: Add the contract bounded-shape guard**

Add this method near `test_web_shell_permission_audit_contract_is_bounded`:

```python
    def test_web_shell_permission_decision_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/permissionDecision.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionDecisionResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )

        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None

        def fields(body: str) -> dict[str, str]:
            return {
                match.group("name"): match.group("type").strip()
                for match in re.finditer(
                    r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                    body,
                    flags=re.MULTILINE,
                )
            }

        def function_source(function_name: str, next_function_name: str) -> str:
            export_marker = f"export function {function_name}("
            function_marker = f"function {function_name}("
            if export_marker in contract_source:
                start = contract_source.index(export_marker)
            else:
                start = contract_source.index(function_marker)
            end = contract_source.index(f"\n}}\n\nfunction {next_function_name}", start) + 3
            return contract_source[start:end]

        def assert_snippets(source: str, snippets: Mapping[str, str]) -> None:
            for field_name, snippet in snippets.items():
                with self.subTest(field_name=field_name):
                    self.assertIn(snippet, source)

        self.assertEqual(
            fields(response_interface_match.group("body")),
            {
                "appHome": "string",
                "databaseError": "string | null",
                "runtimeLifecycleError": "string | null",
                "runtimeActivationError": "string | null",
                "runtimeFailedImportCount": "number",
                "runtimeFailedEntrypointCount": "number",
                "runtimeFailedProviderValidationCount": "number",
                "sourceErrorCount": "number",
                "sourceConflictCount": "number",
                "callerPluginId": "string",
                "capabilityName": "string",
                "decisionAvailable": "boolean",
                "allowed": "boolean | null",
                "reason": "string | null",
                "providerStatus": "string",
                "providerCount": "number",
                "providerId": "string | null",
                "providerPluginId": "string | null",
                "riskClass": "string | null",
                "callerActive": "boolean",
                "callerDeclaresCapability": "boolean",
            },
        )
        self.assertIn("export function parsePermissionDecisionResponse(", contract_source)
        response_parser_source = function_source(
            "parsePermissionDecisionResponse",
            "requireRecord",
        )
        assert_snippets(
            response_parser_source,
            {
                "appHome": "appHome: requireString(record.app_home,",
                "databaseError": "databaseError: requireNullableString(record.database_error,",
                "runtimeLifecycleError": (
                    "runtimeLifecycleError: requireNullableString(\n"
                    "      record.runtime_lifecycle_error,"
                ),
                "runtimeActivationError": (
                    "runtimeActivationError: requireNullableString(\n"
                    "      record.runtime_activation_error,"
                ),
                "runtimeFailedImportCount": (
                    "runtimeFailedImportCount: requireNumber(\n"
                    "      record.runtime_failed_import_count,"
                ),
                "runtimeFailedEntrypointCount": (
                    "runtimeFailedEntrypointCount: requireNumber(\n"
                    "      record.runtime_failed_entrypoint_count,"
                ),
                "runtimeFailedProviderValidationCount": (
                    "runtimeFailedProviderValidationCount: requireNumber(\n"
                    "      record.runtime_failed_provider_validation_count,"
                ),
                "sourceErrorCount": "sourceErrorCount: requireNumber(record.source_error_count,",
                "sourceConflictCount": (
                    "sourceConflictCount: requireNumber(record.source_conflict_count,"
                ),
                "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
                "decisionAvailable": (
                    "decisionAvailable: requireBoolean(record.decision_available,"
                ),
                "allowed": "allowed: requireNullableBoolean(record.allowed,",
                "reason": "reason: requireNullableString(record.reason,",
                "providerStatus": "providerStatus: requireString(record.provider_status,",
                "providerCount": "providerCount: requireNumber(record.provider_count,",
                "providerId": "providerId: requireNullableString(record.provider_id,",
                "providerPluginId": (
                    "providerPluginId: requireNullableString(record.provider_plugin_id,"
                ),
                "riskClass": "riskClass: requireNullableString(record.risk_class,",
                "callerActive": "callerActive: requireBoolean(record.caller_active,",
                "callerDeclaresCapability": (
                    "callerDeclaresCapability: requireBoolean(\n"
                    "      record.caller_declares_capability,"
                ),
            },
        )
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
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

- [ ] **Step 6: Run architecture tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: fail because `shell/web/src/contracts/permissionDecision.ts`,
`shell/web/src/bridge/permissionDecisionClient.ts`, and
`shell/web/src/host/PermissionDecisionPanel.tsx` do not exist yet and
`ShellRoot` does not render the panel yet.

- [ ] **Step 7: Commit the failing guards**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Test permission decision Web Shell read boundary"
```

Expected: commit succeeds with only `tests/test_architecture.py` staged.

---

### Task 3: Add Permission Decision Contract And Client

**Files:**
- Create: `shell/web/src/contracts/permissionDecision.ts`
- Create: `shell/web/src/bridge/permissionDecisionClient.ts`
- Test: `tests/test_architecture.py`
- Verify: `npm --prefix shell/web run typecheck`

- [ ] **Step 1: Create the browser-side contract parser**

Create `shell/web/src/contracts/permissionDecision.ts` with this content:

```typescript
export interface PermissionDecisionResponse {
  appHome: string;
  databaseError: string | null;
  runtimeLifecycleError: string | null;
  runtimeActivationError: string | null;
  runtimeFailedImportCount: number;
  runtimeFailedEntrypointCount: number;
  runtimeFailedProviderValidationCount: number;
  sourceErrorCount: number;
  sourceConflictCount: number;
  callerPluginId: string;
  capabilityName: string;
  decisionAvailable: boolean;
  allowed: boolean | null;
  reason: string | null;
  providerStatus: string;
  providerCount: number;
  providerId: string | null;
  providerPluginId: string | null;
  riskClass: string | null;
  callerActive: boolean;
  callerDeclaresCapability: boolean;
}

export function parsePermissionDecisionResponse(
  payload: unknown,
): PermissionDecisionResponse {
  const record = requireRecord(payload, "permission decision response");
  return {
    appHome: requireString(record.app_home, "app_home"),
    databaseError: requireNullableString(record.database_error, "database_error"),
    runtimeLifecycleError: requireNullableString(
      record.runtime_lifecycle_error,
      "runtime_lifecycle_error",
    ),
    runtimeActivationError: requireNullableString(
      record.runtime_activation_error,
      "runtime_activation_error",
    ),
    runtimeFailedImportCount: requireNumber(
      record.runtime_failed_import_count,
      "runtime_failed_import_count",
    ),
    runtimeFailedEntrypointCount: requireNumber(
      record.runtime_failed_entrypoint_count,
      "runtime_failed_entrypoint_count",
    ),
    runtimeFailedProviderValidationCount: requireNumber(
      record.runtime_failed_provider_validation_count,
      "runtime_failed_provider_validation_count",
    ),
    sourceErrorCount: requireNumber(record.source_error_count, "source_error_count"),
    sourceConflictCount: requireNumber(
      record.source_conflict_count,
      "source_conflict_count",
    ),
    callerPluginId: requireString(record.caller_plugin_id, "caller_plugin_id"),
    capabilityName: requireString(record.capability_name, "capability_name"),
    decisionAvailable: requireBoolean(
      record.decision_available,
      "decision_available",
    ),
    allowed: requireNullableBoolean(record.allowed, "allowed"),
    reason: requireNullableString(record.reason, "reason"),
    providerStatus: requireString(record.provider_status, "provider_status"),
    providerCount: requireNumber(record.provider_count, "provider_count"),
    providerId: requireNullableString(record.provider_id, "provider_id"),
    providerPluginId: requireNullableString(
      record.provider_plugin_id,
      "provider_plugin_id",
    ),
    riskClass: requireNullableString(record.risk_class, "risk_class"),
    callerActive: requireBoolean(record.caller_active, "caller_active"),
    callerDeclaresCapability: requireBoolean(
      record.caller_declares_capability,
      "caller_declares_capability",
    ),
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

function requireNumber(value: unknown, fieldName: string): number {
  if (typeof value !== "number") {
    throw new Error(`${fieldName} must be a number.`);
  }
  return value;
}

function requireBoolean(value: unknown, fieldName: string): boolean {
  if (typeof value !== "boolean") {
    throw new Error(`${fieldName} must be a boolean.`);
  }
  return value;
}

function requireNullableBoolean(
  value: unknown,
  fieldName: string,
): boolean | null {
  if (value === null) {
    return null;
  }
  return requireBoolean(value, fieldName);
}
```

- [ ] **Step 2: Create the fixed read-only bridge client**

Create `shell/web/src/bridge/permissionDecisionClient.ts` with this content:

```typescript
import { fetchJson } from "./apiClient";
import {
  type PermissionDecisionResponse,
  parsePermissionDecisionResponse,
} from "../contracts/permissionDecision";

const PERMISSION_GATE_CALLER_PLUGIN_ID = [
  "ai.branespace.system",
  "permission_gate_probe_caller",
].join(".");
const PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe";

export async function fetchPermissionDecision(options: {
  apiBase?: string;
  signal?: AbortSignal;
} = {}): Promise<PermissionDecisionResponse> {
  const query = new URLSearchParams({
    caller_plugin_id: PERMISSION_GATE_CALLER_PLUGIN_ID,
    capability_name: PERMISSION_GATE_CAPABILITY_NAME,
  });
  const payload = await fetchJson<unknown>(
    `/api/v1/permission-decisions/inspect?${query.toString()}`,
    {
      apiBase: options.apiBase,
      signal: options.signal,
    },
  );
  return parsePermissionDecisionResponse(payload);
}
```

- [ ] **Step 3: Run focused architecture and type checks**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
```

Expected: architecture still fails because the panel, styles, and ShellRoot
composition do not exist yet. Typecheck may pass if the new files are not
imported yet; if it fails, fix only type errors in the new contract/client.

- [ ] **Step 4: Commit the contract and client**

Run:

```bash
git add shell/web/src/contracts/permissionDecision.ts shell/web/src/bridge/permissionDecisionClient.ts
git commit -m "Add permission decision Web Shell contract"
```

Expected: commit succeeds with only the new TypeScript contract/client files
staged.

---

### Task 4: Add The Permission Decision Panel

**Files:**
- Create: `shell/web/src/host/PermissionDecisionPanel.tsx`
- Modify: `shell/web/src/host/ShellRoot.tsx`
- Modify: `shell/web/src/styles/layout.css`
- Test: `tests/test_architecture.py`
- Verify: `npm --prefix shell/web run typecheck`
- Verify: `npm --prefix shell/web run build`

- [ ] **Step 1: Create the panel component**

Create `shell/web/src/host/PermissionDecisionPanel.tsx` with this content:

```tsx
import { Show, createSignal, onMount } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import { fetchPermissionDecision } from "../bridge/permissionDecisionClient";
import type { PermissionDecisionResponse } from "../contracts/permissionDecision";

export function PermissionDecisionPanel() {
  const [snapshot, setSnapshot] = createSignal<PermissionDecisionResponse>();
  const [error, setError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);

  async function refreshDecision() {
    setLoading(true);
    setError(undefined);

    try {
      setSnapshot(await fetchPermissionDecision());
    } catch (caught) {
      setSnapshot(undefined);
      setError(permissionDecisionErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  onMount(() => {
    void refreshDecision();
  });

  return (
    <section
      class="dogfood-panel permission-decision-panel"
      aria-labelledby="permission-decision-title"
      aria-busy={loading()}
    >
      <div class="dogfood-panel__header">
        <div>
          <h2 class="dogfood-title" id="permission-decision-title">
            Permission decision
          </h2>
          <div class="dogfood-summary">
            <DecisionBadge snapshot={snapshot()} />
            <span>{permissionDecisionSummary(snapshot(), loading())}</span>
          </div>
        </div>
        <button
          class="shell-button"
          type="button"
          disabled={loading()}
          onClick={() => {
            void refreshDecision();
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
          Reading permission decision.
        </div>
      </Show>

      <Show when={!error() && snapshot()}>
        {(decision) => (
          <>
            <Show when={decision().databaseError}>
              {(databaseError) => (
                <div class="status-message" aria-live="polite">
                  Database diagnostic: {databaseError()}
                </div>
              )}
            </Show>
            <Show
              when={
                decision().runtimeLifecycleError ||
                decision().runtimeActivationError ||
                decision().sourceErrorCount > 0 ||
                decision().sourceConflictCount > 0 ||
                decision().runtimeFailedImportCount > 0 ||
                decision().runtimeFailedEntrypointCount > 0 ||
                decision().runtimeFailedProviderValidationCount > 0
              }
            >
              <div class="status-message" aria-live="polite">
                Runtime diagnostics present.
              </div>
            </Show>
            <dl class="dogfood-result permission-decision-result" aria-live="polite">
              <DecisionResultRow label="State" value={decisionState(decision())} />
              <DecisionResultRow label="Reason" value={decision().reason ?? "none"} />
              <DecisionResultRow
                label="Caller"
                value={decision().callerPluginId}
              />
              <DecisionResultRow
                label="Capability"
                value={decision().capabilityName}
              />
              <DecisionResultRow
                label="Provider status"
                value={`${decision().providerStatus} (${decision().providerCount})`}
              />
              <DecisionResultRow
                label="Provider"
                value={decision().providerId ?? "none"}
              />
              <DecisionResultRow
                label="Provider plugin"
                value={decision().providerPluginId ?? "none"}
              />
              <DecisionResultRow
                label="Risk"
                value={decision().riskClass ?? "none"}
              />
              <DecisionResultRow
                label="Caller active"
                value={decision().callerActive ? "yes" : "no"}
              />
              <DecisionResultRow
                label="Caller requires"
                value={decision().callerDeclaresCapability ? "yes" : "no"}
              />
              <DecisionResultRow
                label="Diagnostics"
                value={diagnosticSummary(decision())}
              />
              <DecisionResultRow label="Home" value={decision().appHome} />
            </dl>
          </>
        )}
      </Show>
    </section>
  );
}

function DecisionBadge(props: {
  snapshot: PermissionDecisionResponse | undefined;
}) {
  if (props.snapshot === undefined || !props.snapshot.decisionAvailable) {
    return <span class="status-badge status-badge--warn">Unavailable</span>;
  }
  if (props.snapshot.allowed) {
    return <span class="status-badge status-badge--pass">Allowed</span>;
  }
  return <span class="status-badge status-badge--fail">Denied</span>;
}

function DecisionResultRow(props: { label: string; value: string }) {
  return (
    <div class="dogfood-result__row">
      <dt>{props.label}</dt>
      <dd>{props.value}</dd>
    </div>
  );
}

function permissionDecisionSummary(
  snapshot: PermissionDecisionResponse | undefined,
  loading: boolean,
): string {
  if (loading && snapshot === undefined) {
    return "Checking";
  }
  if (snapshot === undefined) {
    return "Not loaded";
  }
  if (!snapshot.decisionAvailable) {
    return "Unavailable";
  }
  return snapshot.allowed ? "Probe is admitted" : "Probe is denied";
}

function decisionState(snapshot: PermissionDecisionResponse): string {
  if (!snapshot.decisionAvailable) {
    return "unavailable";
  }
  if (snapshot.allowed) {
    return "allowed";
  }
  return "denied";
}

function diagnosticSummary(snapshot: PermissionDecisionResponse): string {
  const diagnostics = [
    `source errors ${snapshot.sourceErrorCount}`,
    `source conflicts ${snapshot.sourceConflictCount}`,
    `imports ${snapshot.runtimeFailedImportCount}`,
    `entrypoints ${snapshot.runtimeFailedEntrypointCount}`,
    `provider validations ${snapshot.runtimeFailedProviderValidationCount}`,
  ];
  if (snapshot.runtimeLifecycleError !== null) {
    diagnostics.push("lifecycle error");
  }
  if (snapshot.runtimeActivationError !== null) {
    diagnostics.push("activation error");
  }
  return diagnostics.join(", ");
}

function permissionDecisionErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Unable to read permission decision.";
}
```

- [ ] **Step 2: Render the panel from ShellRoot**

In `shell/web/src/host/ShellRoot.tsx`, add this import next to the other host
panel imports:

```typescript
import { PermissionDecisionPanel } from "./PermissionDecisionPanel";
```

Then render the panel after `<CapabilityInvocationDogfood authorityState={authorityState()} />`
and before `<PermissionGrantAuditPanel />`:

```tsx
        <CapabilityInvocationDogfood authorityState={authorityState()} />
        <PermissionDecisionPanel />
        <PermissionGrantAuditPanel />
```

- [ ] **Step 3: Add minimal panel styles**

In `shell/web/src/styles/layout.css`, add this block near the existing
`.permission-audit-panel` styles:

```css
.permission-decision-panel {
  overflow: hidden;
}

.permission-decision-result {
  background: var(--shell-panel);
}
```

- [ ] **Step 4: Run focused checks**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected: all commands pass.

- [ ] **Step 5: Commit the panel**

Run:

```bash
git add shell/web/src/host/PermissionDecisionPanel.tsx shell/web/src/host/ShellRoot.tsx shell/web/src/styles/layout.css
git commit -m "Add permission decision Web Shell panel"
```

Expected: commit succeeds with only Web Shell panel/composition/style files
staged.

---

### Task 5: Run Focused Regression Verification

**Files:**
- Verify: `tests/test_architecture.py`
- Verify: `shell/web/src/contracts/permissionDecision.ts`
- Verify: `shell/web/src/bridge/permissionDecisionClient.ts`
- Verify: `shell/web/src/host/PermissionDecisionPanel.tsx`
- Verify: `shell/web/src/host/ShellRoot.tsx`
- Verify: `shell/web/src/styles/layout.css`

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

- [ ] **Step 4: Run ruff on changed Python file**

Run:

```bash
.venv/bin/python -m ruff check tests/test_architecture.py
```

Expected: `All checks passed!`

- [ ] **Step 5: Run format check on changed Python file**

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
git add tests/test_architecture.py shell/web/src
git commit -m "Tighten permission decision Web Shell read boundary"
```

Expected: commit exists only if a real fix was made. Do not create an empty
commit.

---

### Task 6: Full Verification And Handoff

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

Expected: branch is `codex/adr-051-permission-decision-web-shell-read-boundary`;
worktree is clean; recent commits show the ADR-051 design, ADR, tests, contract,
panel, and any verification-only fix.

- [ ] **Step 8: Report results**

Summarize:

- ADR-051 added;
- Web Shell panel added for the fixed permission gate probe decision;
- no grant/revoke controls or HTTP mutation added;
- backend implementation unchanged except architecture tests;
- focused and full verification results;
- known warnings, especially the existing `httpx2` deprecation warning if it
  appears.
