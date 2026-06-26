# ADR-049: Permission Audit Web Shell Read Boundary

Date: 2026-06-26

## Status

Accepted

## Context

ADR-045 added the first high-risk permission-gated dogfood path. ADR-046 added
explicit grant revocation. ADR-047 made grant/revoke lifecycle history
inspectable through a transport-neutral app-service query and CLI command.
ADR-048 then exposed that same bounded, metadata-only audit history through a
read-only local HTTP endpoint:

```http
GET /api/v1/permission-grants/audit
```

The Web Shell currently shows local node status and a narrow capability
invocation dogfood control. It does not display permission audit history and it
does not expose permission grant or revoke controls.

The next useful dogfood step is a small read-only browser view over the
accepted ADR-048 HTTP contract. This should let a local operator see recent
grant, revoke, and re-grant facts without opening the CLI or raw event ledger.
It must not become browser permission management, a grant/revoke UX, a generic
event browser, or a command surface.

This remains separate from:

- permission grant or revoke mutation;
- HTTP permission mutation;
- permission prompts;
- command authority changes;
- idempotency;
- capability invocation;
- provider routing or invocation;
- plugin runtime loading;
- source plugin discovery;
- settings, secrets, sandboxing, marketplace, or cloud sync;
- plugin-provided frontend surfaces; and
- a full permission management UX.

## Options Considered

### Option A: Keep Permission Audit Outside The Web Shell

Do not add a browser view. Operators can use the ADR-047 CLI command or the
ADR-048 HTTP endpoint directly.

This is lowest risk, but it leaves the new HTTP contract undogfooded by the
local shell and keeps permission audit visibility less discoverable than local
node status and the current capability probe.

### Option B: Add A Read-Only Web Shell Audit Panel

Add a compact first-party Web Shell panel that reads the ADR-048 endpoint,
parses the typed response, and displays bounded audit metadata.

This dogfoods the HTTP read boundary without introducing grant/revoke
mutation, command authority, idempotency, plugin source roots, runtime loading,
or generic permission management.

### Option C: Add A Filtered/Paginated Audit Explorer

Add richer controls for caller plugin filters, capability filters,
`after_sequence`, and pagination.

This is useful in a future ADR, but it is too much browser interaction for the
first shell audit boundary. Filtering and pagination controls can be added
after the basic read-only panel proves the contract and presentation model.

### Option D: Add Web Shell Grant/Revoke Controls With Audit History

Display audit history and add permission grant/revoke actions in the same Web
Shell surface.

This is rejected. Browser permission mutation requires a separate authority,
user-intent, CSRF/confusion, audit, and recovery design. Audit visibility must
not quietly introduce permission management.

## Decision

Use Option B.

Add a read-only Web Shell permission audit panel over:

```http
GET /api/v1/permission-grants/audit?limit=50
```

The panel is a diagnostic display, not a permission management UI. It may
manually refresh the current bounded snapshot, but it must not grant, revoke,
prompt, retry commands, reserve idempotency, attach command authority, load
plugins, invoke providers, or inspect plugin source roots.

The first implementation should keep query use deliberately small:

- send `limit=50`;
- omit `caller_plugin_id`;
- omit `capability_name`;
- omit `after_sequence` unless the implementation needs an explicit default;
- never send `plugin_source_root` or source path values.

Richer filtering and pagination remain future work.

## Shell Read Contract

The Web Shell may add a dedicated read-only contract and bridge client:

```text
shell/web/src/contracts/permissionGrantAudit.ts
shell/web/src/bridge/permissionGrantAuditClient.ts
```

The bridge may call only:

```http
GET /api/v1/permission-grants/audit?limit=50
Accept: application/json
```

The bridge must not attach:

- `Authorization`;
- `Idempotency-Key`;
- command authority tokens;
- shell handoff codes;
- plugin source root query parameters;
- caller or capability filters from free-form UI inputs;
- request bodies; or
- mutation methods.

The contract parser should expose only the ADR-048 response fields needed by
the UI:

- top-level `app_home`;
- `database_error`;
- `after_sequence`;
- `limit`;
- `caller_plugin_id`;
- `capability_name`;
- `returned_count`;
- `invalid_entry_count`;
- valid `entries`;
- `invalid_entries`.

The parser should reject malformed response shapes with bounded client-side
errors. It must not retain or display raw response dumps, raw payload JSON,
stack traces, headers, authority tokens, idempotency keys, source paths,
provider payloads, or plugin internals.

## UI Boundary

The Web Shell may add a compact panel such as:

```text
shell/web/src/host/PermissionGrantAuditPanel.tsx
```

`ShellRoot` may render this panel near the existing local node status and
capability probe panels. The panel should use the existing shell CSS patterns
for panel headers, status messages, rows, and buttons.

The panel may show:

- loading state;
- connection or parse error state;
- database diagnostic state from `database_error`;
- empty audit history state;
- returned count and invalid entry count;
- a manual `Refresh` button;
- valid entry rows with sequence, action, caller plugin id, capability name,
  risk class, actor id, and creation timestamp;
- invalid entry rows with sequence, event type, creation timestamp, and bounded
  error string.

The panel must not show:

- raw event payloads;
- malformed payload fields or values;
- secret values;
- request headers;
- command authority tokens;
- idempotency keys;
- provider payloads or responses;
- handler or module names;
- local source paths;
- tracebacks;
- plugin source roots; or
- generic event data.

The panel must not include:

- grant buttons;
- revoke buttons;
- prompt approval buttons;
- text inputs for caller plugin id or capability name;
- plugin lifecycle controls;
- settings forms;
- JSON editors;
- provider selectors;
- command history;
- response replay;
- background polling;
- automatic retries; or
- plugin-provided frontend surfaces.

## Error Handling

The panel should distinguish:

- request in flight;
- unavailable HTTP surface or network failure;
- non-OK HTTP response;
- malformed response shape;
- missing database diagnostic;
- empty result set; and
- invalid audit diagnostics returned by the server.

All displayed errors should be bounded, human-readable strings. The panel
should not display raw exceptions, stack traces, full response bodies, or
request metadata.

Manual refresh may re-read the endpoint. Refresh must not carry command
authority, idempotency keys, or mutation intent.

## Package Boundaries

- `shell/web/src/contracts` owns browser-side TypeScript response contracts and
  parsing.
- `shell/web/src/bridge` owns the read-only HTTP client call.
- `shell/web/src/host` owns the visible panel and shell composition.
- `shell/web/src/styles` may receive small additions that follow existing panel
  and row patterns.
- `surfaces/http`, `app/server`, `app/services`, `kernel`, and `data_layer`
  should not change for this ADR unless implementation discovers a test-only
  gap in the already accepted ADR-048 read contract.
- top-level `plugins/` remains a source catalog and is not imported by the Web
  Shell or Python source.

The shell audit client should use the existing generic shell API helper for
plain JSON `GET` requests. It should not create a new transport abstraction or
copy command-authority behavior from the capability invocation dogfood client.

## Architecture Guards

Architecture tests should deliberately update the ADR-048 guard that currently
forbids Web Shell audit references. The new guard should allow this specific
read-only audit display while still forbidding permission mutation and broader
permission management.

Tests should guard that:

1. Web Shell source may reference `/api/v1/permission-grants/audit` only from
   the dedicated permission audit bridge/client path.
2. Web Shell source does not call `POST`, `PUT`, `PATCH`, or `DELETE` for
   permission grant audit or permission grant lifecycle routes.
3. Web Shell source does not reference grant/revoke command routes,
   `permission-grants grant`, `permission-grants revoke`, or equivalent
   mutation labels.
4. Web Shell audit code does not reference `Authorization`, `Idempotency-Key`,
   command authority token accessors, shell handoff codes, or idempotency key
   generators.
5. Web Shell audit code does not reference `plugin_source_root`,
   `plugin_source_roots`, `source_root`, or `source_roots`.
6. Web Shell audit code does not use `localStorage`, `sessionStorage`,
   `indexedDB`, `document.cookie`, or URL-token storage.
7. Web Shell audit UI does not expose grant, revoke, approve, prompt, provider,
   lifecycle, settings, JSON payload, command history, replay, or plugin source
   controls.
8. Existing HTTP route guards still forbid HTTP grant/revoke mutation.
9. Existing top-level `plugins/` import guards remain intact.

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
testing. A TypeScript test harness can be designed in a future ADR if shell
logic grows beyond these small diagnostic panels.

Manual smoke testing should start the local server, open the Web Shell, and
confirm that the panel can show:

- an empty audit state;
- grant/revoke/regrant entries after CLI lifecycle commands;
- missing database diagnostics when pointed at a fresh home; and
- bounded invalid-entry diagnostics if test fixtures create malformed audit
  events.

## Consequences

Positive consequences:

- Permission audit history becomes visible in the local shell through the
  accepted ADR-048 read boundary.
- The browser dogfoods permission audit inspection without introducing
  permission mutation.
- The shell gains a useful operational diagnostic for understanding high-risk
  grant lifecycle state.
- Architecture tests become more precise: read-only audit display is allowed,
  while grant/revoke controls remain forbidden.

Tradeoffs:

- The Web Shell gains another first-party diagnostic panel before a full
  permission UX exists.
- The panel exposes permission audit metadata to local browser users who can
  access the local shell.
- Guard language must distinguish allowed audit visibility from forbidden
  permission management.

## Non-Goals

This ADR does not add:

- Web Shell grant controls;
- Web Shell revoke controls;
- permission prompt UX;
- HTTP grant mutation;
- HTTP revoke mutation;
- command authority changes;
- idempotency changes;
- capability invocation changes;
- provider routing or invocation;
- plugin runtime loading;
- source plugin discovery;
- plugin lifecycle controls;
- settings or secrets UI;
- background polling;
- automatic refresh;
- pagination controls;
- caller or capability filter controls;
- generic event browsing;
- raw event payload display;
- persistent browser storage;
- plugin-provided frontend surfaces;
- new backend endpoints;
- new database tables; or
- new kernel primitives.

## Acceptance Criteria

1. The Web Shell displays a read-only permission audit panel backed by
   `GET /api/v1/permission-grants/audit?limit=50`.
2. The panel displays grant, revoke, and re-grant audit entries returned by
   ADR-048.
3. The panel displays bounded invalid-entry diagnostics without raw payload
   fields or values.
4. The panel displays missing database diagnostics without creating homes or
   databases.
5. The panel has a manual refresh action that only re-reads the audit endpoint.
6. The Web Shell audit client does not attach `Authorization`,
   `Idempotency-Key`, command authority tokens, handoff codes, request bodies,
   source roots, or plugin source roots.
7. The Web Shell does not add grant, revoke, prompt, provider, lifecycle,
   settings, JSON payload, command history, replay, or source-root controls.
8. Backend Python packages do not change except for architecture tests unless
   implementation discovers a test-only gap in the accepted ADR-048 contract.
9. Architecture tests allow the read-only Web Shell audit display and continue
   to forbid Web Shell permission grant/revoke controls and HTTP grant/revoke
   mutation.
10. `npm --prefix shell/web run typecheck`, `npm --prefix shell/web run build`,
    and `tests.test_architecture` pass.

## Follow-Up Work

Likely follow-up ADRs:

- Web Shell permission audit filters and pagination;
- Web Shell permission decision/preflight inspection;
- permission prompt and recovery model;
- Web Shell grant/revoke UX only after a dedicated authority and user-intent
  design;
- TypeScript test harness for Web Shell parser/client behavior if shell logic
  grows materially;
- durable audit projection tables if direct event reads become insufficient.
