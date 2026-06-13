# Blank Web Shell Design

## Status

Proposed for implementation planning.

## Goal

Create the first browser Web Shell under `shell/web/` as a blank, read-only
human-facing shell that proves the local branespace node is alive through
`GET /api/v1/status`.

## Context

Milestone 1 Prelude has established these boundaries:

- top-level `plugins/` is an inert source catalog;
- plugin source discovery is explicitly supplied and deterministic;
- plugin lifecycle state distinguishes source-discovered, installed, enabled,
  activated, runtime-loaded, disabled, and failed states;
- declared capabilities are catalog knowledge only;
- active capability providers remain separate from declared capabilities;
- activation preflight is read-only and does not load plugin runtime code.

ADR-006 reserves top-level `shell/web/` for the browser frontend source. The
first shell implementation should be a blank status shell, not chat, not the 3D
scene, and not plugin UI.

## Non-Goals

This slice must not add:

- Three.js or a scene viewport;
- chat UI;
- model provider UI or model calls;
- memory UI;
- plugin frontend packages;
- Web Components for plugin surfaces;
- sandboxed iframe hosting;
- WebSocket, SSE, or streaming;
- frontend durable state that duplicates the local node;
- backend mutations;
- Python packaging of built shell assets;
- serving static shell assets from `branespace/surfaces/http`;
- changes to the kernel, data layer, plugin lifecycle, activation, migrations,
  capability registry, or permission broker.

## Decision

Add a minimal TypeScript, SolidJS, and Vite project under:

```text
shell/web/
```

The shell is source-only in this slice. It is not part of the Python package and
is not served by `branespace serve` yet.

The shell calls only:

```text
GET /api/v1/status
```

It renders:

- branespace product identity and tagline;
- connection state to the local HTTP node;
- the status checks returned by `/api/v1/status`;
- an empty `SurfaceHost`;
- an empty `OverlayHost`.

The shell must not know SQLite schemas, migration internals, Python service
classes, plugin implementation modules, or runtime provider classes.

## Repository Shape

The implementation should create this source boundary:

```text
shell/
  web/
    README.md
    index.html
    package.json
    tsconfig.json
    vite.config.ts
    src/
      main.tsx
      host/
        App.tsx
        ShellRoot.tsx
        SurfaceHost.tsx
        OverlayHost.tsx
      bridge/
        apiClient.ts
        statusClient.ts
      contracts/
        status.ts
      styles/
        tokens.css
        layout.css
```

Do not add root workspaces yet. A single `shell/web/package.json` is enough
until plugin frontend packages exist.

Add `.gitignore` entries for frontend generated files:

```text
shell/web/node_modules/
shell/web/dist/
shell/web/.vite/
```

Do not add `branespace/assets/shell/` in this slice.

## Frontend Contracts

The shell should define local DTO types for the current HTTP status response:

```ts
export type StatusState = "pass" | "warn" | "fail";

export interface StatusCheck {
  name: string;
  state: StatusState;
  detail: string;
}

export interface KernelStatus {
  healthy: boolean;
  checks: StatusCheck[];
}
```

These types are manually maintained for now. OpenAPI generation is a later
option, not part of this slice. The `warn` value is included because the
backend status domain currently supports `pass`, `warn`, and `fail` even though
the initialized local-node response usually contains only `pass`.

## API Bridge

HTTP calls belong under `src/bridge/`.

`apiClient.ts` should own:

- base URL normalization;
- JSON response parsing;
- HTTP status error handling;
- user-facing connection errors as typed failures.

`statusClient.ts` should expose a narrow function:

```ts
fetchKernelStatus(apiBase?: string): Promise<KernelStatus>
```

The default base URL should be same-origin so the future packaged shell can call
the Python server directly.

During Vite development, browser requests should still be same-origin. Vite
should proxy `/api` to the local Python node instead of changing backend CORS or
making the browser call a different origin directly.

Do not scatter `fetch` calls through components.

## Shell State

The browser may own only ephemeral state in this slice:

- request loading state;
- latest fetched status snapshot;
- latest fetch error;
- manual refresh trigger.

It must not persist status data in local storage, IndexedDB, or another browser
database. It must not invent frontend truth for plugins, capabilities, jobs,
runs, branes, settings, or activation.

## UI Scope

The first screen should be the actual shell, not a marketing landing page.

The UI should be quiet, operational, and status-oriented:

- show the branespace name and tagline;
- show whether the local node is healthy;
- list status checks in a compact, scannable layout;
- provide a refresh control;
- show an explicit connection error when the HTTP node is not reachable;
- include empty `SurfaceHost` and `OverlayHost` infrastructure without visible
  fake plugin features.

The status panel should use tiny accessibility attributes where they naturally
fit: `aria-busy` while loading and `aria-live="polite"` for status updates.

Do not add a hero section, large decorative graphics, 3D background, chat panel,
memory panel, model selector, plugin marketplace, settings editor, or simulated
future data.

## Development Tooling

Use:

- Vite;
- SolidJS;
- TypeScript;
- CSS variables/plain CSS.

The local machine has Node.js and npm available in an interactive shell through
NVM:

```text
node v24.16.0
npm 11.13.0
```

Codex non-interactive commands may need:

```sh
zsh -lic 'npm --prefix shell/web <command>'
```

or an explicit PATH that includes:

```text
/Users/ivansivak/.nvm/versions/node/v24.16.0/bin
```

The implementation plan must not pretend Node/npm are Python dependencies. A
regular Python install of branespace must remain Node-free.

## Scripts

`shell/web/package.json` should include at least:

```json
{
  "scripts": {
    "dev": "vite",
    "build": "tsc --noEmit && vite build",
    "typecheck": "tsc --noEmit"
  }
}
```

The implementation plan may add a lightweight test script only if it uses
already necessary frontend dependencies. Do not add a browser test framework in
the first shell scaffold unless a concrete rendering risk requires it.

`shell/web/vite.config.ts` should configure a development proxy for `/api`.
The proxy target should default to `http://127.0.0.1:8774` and be overridable
through an environment variable such as `BRANESPACE_API_TARGET`.
The dev server should set `strictPort: true` so port conflicts fail visibly
instead of silently moving the shell to another port.

## Backend Relationship

No backend changes are required for this shell scaffold.

Development flow:

```sh
python -m branespace init --home /tmp/branespace-shell-smoke
python -m branespace serve --home /tmp/branespace-shell-smoke --host 127.0.0.1 --port 8774
cd shell/web
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm run dev
```

The shell should be able to call the local node status endpoint when pointed at
the Vite same-origin `/api/v1/status` path, with Vite proxying that request to
`http://127.0.0.1:8774/api/v1/status`.

Packaged mode is future work:

```text
shell/web source
  -> production build
  -> branespace/assets/shell/
  -> served by branespace/surfaces/http
```

That packaging chain must not be implemented in this slice.

## Security Constraints

The first shell is read-only, but it should not create bad habits:

- no wildcard CORS changes;
- no mutating HTTP routes;
- no auth bypasses;
- no hardcoded secrets;
- no plugin runtime imports;
- no direct references to local filesystem paths from browser code;
- no implicit trust in browser-origin commands.

Future mutating browser APIs will need local auth, origin checks, CSRF strategy,
permission checks, and audit events. This slice avoids those concerns by staying
read-only.

## Verification

Implementation must verify:

- Python status remains healthy:
  - `.venv/bin/python -m unittest discover -s tests`
  - `.venv/bin/ruff check .`
  - `.venv/bin/ruff format --check .`
  - `.venv/bin/python -m pip check`
  - `git diff --check`
- Frontend tooling works:
  - `npm --prefix shell/web install`
  - `npm --prefix shell/web run typecheck`
  - `npm --prefix shell/web run build`
- HTTP integration works manually:
  - start `branespace serve` on loopback;
  - start Vite dev server with `BRANESPACE_API_TARGET` pointing at that server;
  - open the shell;
  - confirm it renders status checks through the same-origin `/api/v1/status`
    path;
  - stop all servers and verify no server session remains active.

If Codex cannot access `npm` through the default non-interactive shell, run npm
through interactive zsh or an explicit NVM PATH and document the command used.

## Acceptance Criteria

The slice is complete only when:

- `shell/web/` exists as a minimal source project;
- `shell/web` typechecks and builds;
- the shell renders real `/api/v1/status` data from a local branespace server;
- the shell has empty `SurfaceHost` and `OverlayHost` components;
- no Python package imports shell code;
- no backend behavior changes are required;
- no feature UI is added beyond status display;
- all Python verification remains green.
