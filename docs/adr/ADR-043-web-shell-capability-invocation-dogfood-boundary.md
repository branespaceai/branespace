# ADR-043: Web Shell Capability Invocation Dogfood Boundary

Date: 2026-06-25

## Status

Accepted

## Context

ADR-039 defined the local HTTP capability invocation command boundary.
ADR-040 added host-owned local HTTP command authority and bounded durable
idempotency. ADR-041 admitted exactly one mutating local HTTP command:

```http
POST /api/v1/capability-invocations
```

ADR-042 then added a trusted Web Shell bootstrap path that can redeem a
process-local, one-time handoff code for the process-local local HTTP command
authority token. The Web Shell now has a safe way to receive command authority,
but it still does not use that authority for anything visible.

The project needs the first human-visible dogfood loop for HTTP capability
invocation, but the shell must not become a generic command console. The system
still has no browser plugin lifecycle commands, permission grant UI, payload
schema UI, provider marketplace, durable command queue, streaming runtime,
session auth, or plugin-provided frontend surface contract.

The narrowest useful next step is therefore a fixed diagnostic control that
invokes the existing system provider probe through the existing capability
invocation HTTP command, using the ADR-042 memory-only shell authority token.

## Definitions

A **Web Shell capability invocation dogfood control** is a small, first-party
diagnostic UI element in `shell/web` that invokes one fixed probe capability
through the existing local HTTP command route.

A **fixed probe invocation** is the concrete request:

```json
{
  "caller_plugin_id": "ai.branespace.system.caller_probe",
  "capability_name": "system.provider_probe.observe",
  "provider_id": "ai.branespace.system.provider_probe.default",
  "payload": {}
}
```

A **shell-generated idempotency key** is a browser memory-only key generated for
one button click and sent only through the `Idempotency-Key` header. It is not
persisted, reused across page reloads, accepted from user input, or displayed.

## Options Considered

### Option A: Add Test-Only Shell Client Coverage

Add typed shell bridge code and tests for the invocation command, but do not
add visible UI.

This is safe, but it does not prove the trusted shell launch and human command
path. After ADR-042, the next useful validation is that a shell user can trigger
one real command with the redeemed in-memory authority token.

### Option B: Add A Narrow Visible Probe Invocation Control

Add a small diagnostics control to the existing Web Shell that invokes exactly
the fixed probe invocation. The control uses the memory-only token from
ADR-042, generates a fresh memory-only idempotency key per click, and displays
bounded result diagnostics.

This proves the full dogfood path without generalizing the shell into a command
surface.

### Option C: Add A Generic Capability Invocation Console

Add a UI for arbitrary caller ids, capability names, provider ids, and JSON
payloads.

This is rejected for now. It would create a broad browser command console
before branespace has browser permission grant UX, plugin-specific payload
schemas, provider trust presentation, durable run/job semantics, streaming,
response retention policy, or plugin frontend isolation.

## Decision

Use Option B.

Add a narrow visible Web Shell dogfood control for the fixed system provider
probe invocation. The control may call only:

```http
POST /api/v1/capability-invocations
```

It must require a memory-only ADR-042 authority token and a fresh memory-only
idempotency key. It must not expose a generic request editor, provider chooser,
plugin lifecycle controls, permission grant controls, or command history.

This ADR does not change backend command policy, provider routing, permission
policy, runtime loading, idempotency semantics, trace persistence, or HTTP
route shape. It only lets the Web Shell consume the already-admitted command
for one fixed first-party diagnostic invocation.

## Shell Invocation Contract

The shell bridge may add a dedicated capability invocation client, such as:

```text
shell/web/src/contracts/capabilityInvocation.ts
shell/web/src/bridge/capabilityInvocationClient.ts
```

The client must send:

```http
Authorization: Bearer <memory-only-authority-token>
Idempotency-Key: <memory-only-idempotency-key>
Content-Type: application/json
Accept: application/json
```

The request body must be exactly the fixed probe invocation. The client must not
accept arbitrary caller plugin ids, capability names, provider ids, payloads,
command origins, authority tokens, idempotency keys, runtime controls, lifecycle
controls, permission controls, trace controls, or provider-selection policy
inputs from UI fields.

The bridge may parse and expose only bounded response data needed by the UI,
including:

- `result_state`;
- `result_reason`;
- `requested_provider_id`;
- selected provider metadata already present in `request_envelope`;
- response `data.probe` when the response envelope exists; and
- trace reference fields already returned by the command.

It must not display or log the authority token, idempotency key, request digest,
authority scope, raw headers, full raw response dumps, stack traces, local file
paths, handler names, module names, source paths, secrets, or hidden plugin
internals.

## Authority And Idempotency

The Web Shell may use the ADR-042 token only from memory through
`getCommandAuthorityToken()` or an equivalent memory-only host module boundary.
The token must not be copied into persistent browser storage, URL fragments,
query strings, cookies, logs, events, status diagnostics, or visible UI.

Read-only shell requests, including status and authority handoff, must not
receive the bearer token. The token is attached only by the narrow capability
invocation bridge when the fixed probe command is clicked.

Each click must generate a new idempotency key in browser memory. The first
implementation should use `crypto.randomUUID()` when available and a
`crypto.getRandomValues(...)` fallback otherwise. The idempotency key must not
be user-editable, persisted, displayed, or reused after reload.

The shell must not add retry queues, duplicate replay, response persistence, or
background resend behavior. If the request fails, the UI shows bounded
diagnostics and lets the user click again, producing a new idempotency key.

## UI Boundary

The first UI should be a compact diagnostic control inside the existing Web
Shell shell, near local-node status. It should remain visually subordinate to
the current local-node status view and should use the existing shell style
system.

The UI may show:

- whether command authority is available in the current page process;
- whether a probe invocation is currently running;
- `result_state` and `result_reason`;
- selected provider id when present;
- response `data.probe` when present; and
- trace event sequence or id when present.

The UI must not add:

- a JSON payload editor;
- a provider dropdown;
- caller or capability text inputs;
- plugin install, enable, activate, or deactivate buttons;
- permission grant buttons;
- settings forms;
- command history;
- response replay;
- streaming output;
- background workers;
- chat UI;
- model-provider UI; or
- plugin-provided frontend surfaces.

The dogfood control can report unavailable, denied, handler-missing, duplicate,
or failed states returned by the backend. It must not try to repair those states
through HTTP lifecycle mutation.

## Operational Preconditions

The probe plugins remain explicitly managed through CLI. The Web Shell control
assumes the local home has already been prepared out of band:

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

The server must be started or restarted with the trusted shell launch URL flow
from ADR-042 so the browser page can redeem a fresh handoff code. The Web Shell
must not install, enable, activate, or grant anything over HTTP as part of this
dogfood control.

## Package Boundaries

- `shell/web` owns the visible dogfood control and browser-side request bridge.
- `shell/web` may import only its own shell host, bridge, contract, and style
  modules for this feature.
- `surfaces/http` is not changed by this ADR unless implementation exposes a
  test-only gap in the existing accepted command route.
- `app/server`, `app/services`, `kernel`, and `data_layer` should not change
  for this dogfood slice.
- top-level `plugins/` remains a source catalog and is not imported by the Web
  Shell or branespace Python modules.

Runtime imports remain confined to the existing plugin runtime loading
boundary. The Web Shell invokes the HTTP command route; it does not import
plugin modules, provider handlers, or source catalog files.

## Required Guard Updates

Architecture tests must prove:

1. `Authorization` is attached only by the narrow capability invocation bridge,
   not by read-only status, handoff, or generic fetch paths.
2. `Idempotency-Key` is generated and attached only for the capability
   invocation dogfood client.
3. The dogfood path does not reference `localStorage`, `sessionStorage`,
   `indexedDB`, `document.cookie`, or URL-token storage.
4. The fixed caller, capability, and provider identifiers are confined to the
   dogfood modules.
5. The generic shell API client does not hard-code the bearer token or the
   capability invocation route.
6. The Web Shell does not add plugin lifecycle, permission grant, settings,
   command history, or payload editor controls for this feature.
7. Existing mutating HTTP route allowlists remain unchanged.

## Verification

The implementation must run at least:

```sh
.venv/bin/python -m unittest tests.test_architecture
npm --prefix shell/web run typecheck
```

Before merge, the broader verification should include:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Manual smoke testing should prepare the provider and caller probe plugins
through CLI, start `branespace serve` with `--shell-url`, open the printed
trusted launch URL, click the dogfood control, and confirm a bounded successful
probe result. Event and trace inspection can then confirm that the invocation
used the normal command path.

## Non-Goals

This ADR does not add:

- a generic capability invocation console;
- arbitrary payload editing;
- provider selection UX;
- plugin lifecycle commands over HTTP;
- permission grant commands over HTTP;
- settings mutation;
- token refresh;
- durable browser sessions;
- durable browser command queues;
- background workers;
- streaming invocation;
- response replay;
- provider-specific schemas;
- plugin frontend packages;
- sandboxed plugin UI;
- real model/tool/device providers;
- marketplace or repository behavior;
- new HTTP routes;
- new database tables; or
- new kernel primitives.

## Consequences

The Web Shell gains its first visible mutating dogfood loop while keeping the
mutation surface constrained to the existing capability invocation command.
This validates the ADR-039 through ADR-042 chain without promoting the shell to
a generic command environment.

The design deliberately accepts operational friction: users must prepare probe
plugins through CLI and launch the shell through the trusted handoff URL. That
friction is useful at this phase because it prevents browser convenience from
outrunning command authority, permission, lifecycle, and plugin UI policy.
