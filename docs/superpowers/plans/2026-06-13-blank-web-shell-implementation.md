# Blank Web Shell Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first browser Web Shell under `shell/web/` as a source-only, read-only status shell for `GET /api/v1/status`.

**Architecture:** The Web Shell is a top-level human-facing shell, not Python package code and not durable truth. It uses Vite, SolidJS, TypeScript, and plain CSS. Browser API calls stay same-origin; Vite proxies `/api` to the local Python node during development, avoiding backend CORS changes.

**Tech Stack:** Node.js 24, npm 11, Vite, SolidJS, TypeScript, CSS variables, existing Python unittest/Ruff checks.

---

## Scope

Implement only the Blank Web Shell scaffold.

Allowed:

- `shell/web/` source project;
- Vite + SolidJS + TypeScript;
- same-origin `/api/v1/status` fetch;
- Vite dev proxy for `/api`;
- compact status UI;
- empty `SurfaceHost`;
- empty `OverlayHost`;
- frontend generated-file ignore rules;
- `shell/web/README.md`.

Not allowed:

- Three.js;
- scene viewport;
- chat UI;
- model provider UI or calls;
- memory UI;
- plugin frontend packages;
- Web Components or iframe hosting;
- WebSocket/SSE/streaming;
- browser durable state;
- backend mutations;
- Python package asset bundling;
- serving shell assets from `branespace/surfaces/http`;
- kernel/data-layer/plugin lifecycle/capability/permission changes;
- backend CORS changes.

## Environment Notes

Node and npm are available through the user's NVM-initialized interactive shell:

```text
node v24.16.0
npm 11.13.0
```

Codex non-interactive shell may not see `node` or `npm` on PATH. Prefer commands through interactive zsh:

```sh
zsh -lic 'npm --prefix shell/web <command>'
```

If dependency installation fails because network access is sandboxed, rerun the same npm command with escalation.

## Files

Create:

```text
shell/web/README.md
shell/web/index.html
shell/web/package.json
shell/web/package-lock.json
shell/web/tsconfig.json
shell/web/vite.config.ts
shell/web/src/main.tsx
shell/web/src/host/App.tsx
shell/web/src/host/ShellRoot.tsx
shell/web/src/host/SurfaceHost.tsx
shell/web/src/host/OverlayHost.tsx
shell/web/src/bridge/apiClient.ts
shell/web/src/bridge/statusClient.ts
shell/web/src/contracts/status.ts
shell/web/src/styles/tokens.css
shell/web/src/styles/layout.css
```

Modify:

```text
.gitignore
```

Do not create:

```text
branespace/assets/shell/
shell/web/src/scene/
plugins/*/frontend/
```

---

## Task 1: Web Shell Toolchain And Host Skeleton

**Files:**

- Modify: `.gitignore`
- Create: `shell/web/README.md`
- Create: `shell/web/index.html`
- Create: `shell/web/package.json`
- Create: `shell/web/package-lock.json` through `npm install`
- Create: `shell/web/tsconfig.json`
- Create: `shell/web/vite.config.ts`
- Create: `shell/web/src/main.tsx`
- Create: `shell/web/src/host/App.tsx`
- Create: `shell/web/src/host/ShellRoot.tsx`
- Create: `shell/web/src/host/SurfaceHost.tsx`
- Create: `shell/web/src/host/OverlayHost.tsx`
- Create: `shell/web/src/styles/tokens.css`
- Create: `shell/web/src/styles/layout.css`

- [ ] **Step 1: Add frontend generated-file ignores**

Append these lines to `.gitignore`:

```gitignore

# Web Shell
shell/web/node_modules/
shell/web/dist/
shell/web/.vite/
```

- [ ] **Step 2: Create `shell/web/package.json`**

Create `shell/web/package.json`:

```json
{
  "name": "@branespace/shell-web",
  "version": "0.0.0",
  "private": true,
  "type": "module",
  "scripts": {
    "dev": "vite --host 127.0.0.1",
    "build": "tsc --noEmit && vite build",
    "typecheck": "tsc --noEmit"
  },
  "dependencies": {},
  "devDependencies": {}
}
```

- [ ] **Step 3: Install frontend dependencies**

Run:

```sh
zsh -lic 'npm --prefix shell/web install --save-exact solid-js'
zsh -lic 'npm --prefix shell/web install --save-dev --save-exact @types/node typescript vite vite-plugin-solid'
```

Expected:

```text
shell/web/package-lock.json exists
shell/web/package.json contains exact dependency versions
shell/web/node_modules/ exists but is ignored
```

If the command fails with a network or sandbox permission error, rerun the same command with escalation.

- [ ] **Step 4: Create TypeScript configuration**

Create `shell/web/tsconfig.json`:

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "useDefineForClassFields": true,
    "module": "ESNext",
    "lib": ["DOM", "DOM.Iterable", "ES2022"],
    "moduleResolution": "Bundler",
    "strict": true,
    "noUnusedLocals": true,
    "noUnusedParameters": true,
    "noFallthroughCasesInSwitch": true,
    "jsx": "preserve",
    "jsxImportSource": "solid-js",
    "types": ["vite/client", "node"],
    "skipLibCheck": true,
    "isolatedModules": true
  },
  "include": ["src", "vite.config.ts"]
}
```

- [ ] **Step 5: Create Vite config with same-origin API proxy**

Create `shell/web/vite.config.ts`:

```ts
import { defineConfig, loadEnv } from "vite";
import solid from "vite-plugin-solid";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const apiTarget = env.BRANESPACE_API_TARGET || "http://127.0.0.1:8774";

  return {
    plugins: [solid()],
    server: {
      host: "127.0.0.1",
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": {
          target: apiTarget,
          changeOrigin: false,
        },
      },
    },
  };
});
```

- [ ] **Step 6: Create HTML entrypoint**

Create `shell/web/index.html`:

```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <meta
      name="description"
      content="branespace.ai Web Shell status surface"
    />
    <title>branespace.ai</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
```

- [ ] **Step 7: Create style tokens**

Create `shell/web/src/styles/tokens.css`:

```css
:root {
  color-scheme: light;
  font-family:
    Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  background: #f7f8fa;
  color: #15171a;

  --shell-bg: #f7f8fa;
  --shell-panel: #ffffff;
  --shell-panel-subtle: #f1f3f5;
  --shell-text: #15171a;
  --shell-muted: #5f6875;
  --shell-border: #d8dde4;
  --shell-pass: #147d4f;
  --shell-pass-bg: #e8f6ef;
  --shell-warn: #9a5b00;
  --shell-warn-bg: #fff5db;
  --shell-fail: #b42318;
  --shell-fail-bg: #fff0ed;
  --shell-focus: #1d5fd1;
  --shell-shadow: 0 12px 32px rgba(21, 23, 26, 0.08);
}

* {
  box-sizing: border-box;
}

body {
  margin: 0;
  min-width: 320px;
  min-height: 100vh;
  background: var(--shell-bg);
  color: var(--shell-text);
}

button,
input,
textarea,
select {
  font: inherit;
}
```

- [ ] **Step 8: Create layout CSS**

Create `shell/web/src/styles/layout.css`:

```css
#root {
  min-height: 100vh;
}

.shell-root {
  min-height: 100vh;
  display: grid;
  grid-template-rows: auto 1fr;
}

.shell-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  min-height: 72px;
  padding: 16px clamp(20px, 4vw, 48px);
  border-bottom: 1px solid var(--shell-border);
  background: rgba(255, 255, 255, 0.88);
  backdrop-filter: blur(14px);
}

.shell-brand {
  min-width: 0;
}

.shell-name {
  margin: 0;
  font-size: 1.05rem;
  font-weight: 700;
  line-height: 1.2;
}

.shell-tagline {
  margin: 4px 0 0;
  max-width: 62rem;
  color: var(--shell-muted);
  font-size: 0.9rem;
  line-height: 1.45;
}

.shell-main {
  width: min(100%, 1120px);
  margin: 0 auto;
  padding: 28px clamp(20px, 4vw, 48px) 48px;
}

.status-panel {
  border: 1px solid var(--shell-border);
  border-radius: 8px;
  background: var(--shell-panel);
  box-shadow: var(--shell-shadow);
}

.status-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 20px;
  border-bottom: 1px solid var(--shell-border);
}

.status-title {
  margin: 0;
  font-size: 1rem;
  font-weight: 700;
}

.status-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--shell-muted);
  font-size: 0.9rem;
}

.status-badge {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 700;
  text-transform: uppercase;
}

.status-badge--pass {
  background: var(--shell-pass-bg);
  color: var(--shell-pass);
}

.status-badge--warn {
  background: var(--shell-warn-bg);
  color: var(--shell-warn);
}

.status-badge--fail {
  background: var(--shell-fail-bg);
  color: var(--shell-fail);
}

.status-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.shell-button {
  min-height: 36px;
  padding: 0 14px;
  border: 1px solid var(--shell-border);
  border-radius: 6px;
  background: #ffffff;
  color: var(--shell-text);
  cursor: pointer;
}

.shell-button:hover {
  background: var(--shell-panel-subtle);
}

.shell-button:focus-visible {
  outline: 3px solid color-mix(in srgb, var(--shell-focus), transparent 72%);
  outline-offset: 2px;
}

.shell-button:disabled {
  cursor: wait;
  opacity: 0.62;
}

.status-list {
  display: grid;
  margin: 0;
  padding: 0;
  list-style: none;
}

.status-row {
  display: grid;
  grid-template-columns: 12px minmax(160px, 0.8fr) minmax(0, 1.2fr);
  gap: 12px;
  align-items: center;
  min-height: 48px;
  padding: 10px 20px;
  border-bottom: 1px solid var(--shell-border);
}

.status-row:last-child {
  border-bottom: 0;
}

.status-dot {
  width: 10px;
  height: 10px;
  border-radius: 999px;
}

.status-row--pass .status-dot {
  background: var(--shell-pass);
}

.status-row--warn .status-dot {
  background: var(--shell-warn);
}

.status-row--fail .status-dot {
  background: var(--shell-fail);
}

.status-check-name {
  min-width: 0;
  overflow-wrap: anywhere;
  font-weight: 650;
}

.status-check-detail {
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--shell-muted);
}

.status-message {
  padding: 22px 20px;
  color: var(--shell-muted);
}

.status-message--error {
  color: var(--shell-fail);
  background: var(--shell-fail-bg);
}

.surface-host,
.overlay-host {
  display: contents;
}

@media (max-width: 720px) {
  .shell-header,
  .status-panel__header {
    align-items: flex-start;
    flex-direction: column;
  }

  .status-row {
    grid-template-columns: 12px minmax(0, 1fr);
  }

  .status-check-detail {
    grid-column: 2;
  }
}
```

- [ ] **Step 9: Create host components**

Create `shell/web/src/host/SurfaceHost.tsx`:

```tsx
export function SurfaceHost() {
  return <div class="surface-host" data-shell-surface-host="" />;
}
```

Create `shell/web/src/host/OverlayHost.tsx`:

```tsx
export function OverlayHost() {
  return <div class="overlay-host" data-shell-overlay-host="" />;
}
```

Create `shell/web/src/host/ShellRoot.tsx`:

```tsx
import { OverlayHost } from "./OverlayHost";
import { SurfaceHost } from "./SurfaceHost";

export function ShellRoot() {
  return (
    <div class="shell-root">
      <header class="shell-header">
        <div class="shell-brand">
          <p class="shell-name">branespace.ai</p>
          <p class="shell-tagline">
            Your personal AI operating space for agentic, multimodal human-machine
            collaboration.
          </p>
        </div>
      </header>
      <main class="shell-main">
        <section
          class="status-panel"
          aria-busy={loading()}
          aria-labelledby="status-title"
        >
          <div class="status-panel__header">
            <div>
              <h1 class="status-title" id="status-title">
                Local node
              </h1>
              <div class="status-summary">Status shell initializing</div>
            </div>
          </div>
          <div class="status-message">Checking status</div>
        </section>
        <SurfaceHost />
        <OverlayHost />
      </main>
    </div>
  );
}
```

Create `shell/web/src/host/App.tsx`:

```tsx
import { ShellRoot } from "./ShellRoot";

export function App() {
  return <ShellRoot />;
}
```

Create `shell/web/src/main.tsx`:

```tsx
import { render } from "solid-js/web";

import { App } from "./host/App";
import "./styles/tokens.css";
import "./styles/layout.css";

const root = document.getElementById("root");

if (!(root instanceof HTMLElement)) {
  throw new Error("branespace shell root element was not found.");
}

render(() => <App />, root);
```

- [ ] **Step 10: Create Web Shell README**

Create `shell/web/README.md`:

```md
# branespace Web Shell

This is the browser Web Shell source for branespace.ai.

The Web Shell is a human-facing operating shell over the local branespace node.
It is not the kernel, not the Python package, and not durable truth.

This first scaffold is read-only. It calls `GET /api/v1/status` and renders the
local node status. It does not implement chat, model calls, memory UI, Three.js,
plugin frontend packages, WebSocket/SSE, backend mutations, or shell asset
packaging.

## Development

Start a local branespace node:

```sh
python -m branespace init --home /tmp/branespace-shell-smoke
python -m branespace serve --home /tmp/branespace-shell-smoke --host 127.0.0.1 --port 8774
```

Start the shell:

```sh
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm run dev
```

The browser calls same-origin `/api/v1/status`; Vite proxies `/api` to the
Python node during development.

## Future Packaging

Production builds may later be copied into `branespace/assets/shell/` and served
by the Python HTTP surface. That packaging path is not part of this scaffold.
```

- [ ] **Step 11: Verify ignore rules and frontend build**

Run:

```sh
git check-ignore shell/web/node_modules shell/web/dist shell/web/.vite
zsh -lic 'npm --prefix shell/web run typecheck'
zsh -lic 'npm --prefix shell/web run build'
```

Expected:

```text
shell/web/node_modules
shell/web/dist
shell/web/.vite
```

and both npm scripts exit `0`.

- [ ] **Step 12: Commit Task 1**

Run:

```sh
git add .gitignore shell/web
git commit -m "Scaffold blank web shell host"
```

---

## Task 2: Status Contracts And API Bridge

**Files:**

- Create: `shell/web/src/contracts/status.ts`
- Create: `shell/web/src/bridge/apiClient.ts`
- Create: `shell/web/src/bridge/statusClient.ts`

- [ ] **Step 1: Create status DTO contracts**

Create `shell/web/src/contracts/status.ts`:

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

- [ ] **Step 2: Create narrow API client**

Create `shell/web/src/bridge/apiClient.ts`:

```ts
export type ApiClientErrorKind = "http" | "invalid_json" | "network";

export class ApiClientError extends Error {
  readonly kind: ApiClientErrorKind;
  readonly status: number | undefined;

  constructor(message: string, kind: ApiClientErrorKind, status?: number) {
    super(message);
    this.name = "ApiClientError";
    this.kind = kind;
    this.status = status;
  }
}

export interface JsonRequestOptions {
  apiBase?: string;
  signal?: AbortSignal;
}

export async function fetchJson<T>(
  path: string,
  options: JsonRequestOptions = {},
): Promise<T> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await fetch(url, {
      headers: {
        Accept: "application/json",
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
    return (await response.json()) as T;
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
```

- [ ] **Step 3: Create status client with response validation**

Create `shell/web/src/bridge/statusClient.ts`:

```ts
import { fetchJson } from "./apiClient";
import type { KernelStatus, StatusCheck, StatusState } from "../contracts/status";

export async function fetchKernelStatus(apiBase?: string): Promise<KernelStatus> {
  const payload = await fetchJson<unknown>("/api/v1/status", { apiBase });
  return parseKernelStatus(payload);
}

function parseKernelStatus(payload: unknown): KernelStatus {
  if (!isRecord(payload)) {
    throw new Error("Status response must be a JSON object.");
  }
  if (typeof payload.healthy !== "boolean") {
    throw new Error("Status response healthy field must be a boolean.");
  }
  if (!Array.isArray(payload.checks)) {
    throw new Error("Status response checks field must be an array.");
  }

  return {
    healthy: payload.healthy,
    checks: payload.checks.map(parseStatusCheck),
  };
}

function parseStatusCheck(payload: unknown): StatusCheck {
  if (!isRecord(payload)) {
    throw new Error("Status check must be a JSON object.");
  }
  if (typeof payload.name !== "string") {
    throw new Error("Status check name must be a string.");
  }
  if (!isStatusState(payload.state)) {
    throw new Error("Status check state must be pass, warn, or fail.");
  }
  if (typeof payload.detail !== "string") {
    throw new Error("Status check detail must be a string.");
  }

  return {
    name: payload.name,
    state: payload.state,
    detail: payload.detail,
  };
}

function isStatusState(value: unknown): value is StatusState {
  return value === "pass" || value === "warn" || value === "fail";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
```

- [ ] **Step 4: Verify bridge typecheck and build**

Run:

```sh
zsh -lic 'npm --prefix shell/web run typecheck'
zsh -lic 'npm --prefix shell/web run build'
```

Expected:

```text
both commands exit 0
```

- [ ] **Step 5: Commit Task 2**

Run:

```sh
git add shell/web/src/contracts/status.ts shell/web/src/bridge/apiClient.ts shell/web/src/bridge/statusClient.ts
git commit -m "Add web shell status bridge"
```

---

## Task 3: Render Local Node Status

**Files:**

- Modify: `shell/web/src/host/ShellRoot.tsx`

- [ ] **Step 1: Replace static shell root with status fetching UI**

Replace `shell/web/src/host/ShellRoot.tsx` with:

```tsx
import { For, Show, createSignal, onMount } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import { fetchKernelStatus } from "../bridge/statusClient";
import type { KernelStatus } from "../contracts/status";
import { OverlayHost } from "./OverlayHost";
import { SurfaceHost } from "./SurfaceHost";

export function ShellRoot() {
  const [status, setStatus] = createSignal<KernelStatus>();
  const [error, setError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);

  async function refreshStatus() {
    setLoading(true);
    setError(undefined);

    try {
      setStatus(await fetchKernelStatus());
    } catch (caught) {
      setStatus(undefined);
      setError(statusErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  onMount(() => {
    void refreshStatus();
  });

  return (
    <div class="shell-root">
      <header class="shell-header">
        <div class="shell-brand">
          <p class="shell-name">branespace.ai</p>
          <p class="shell-tagline">
            Your personal AI operating space for agentic, multimodal human-machine
            collaboration.
          </p>
        </div>
      </header>
      <main class="shell-main">
        <section class="status-panel" aria-labelledby="status-title">
          <div class="status-panel__header">
            <div>
              <h1 class="status-title" id="status-title">
                Local node
              </h1>
              <StatusSummary status={status()} loading={loading()} />
            </div>
            <div class="status-actions">
              <button
                class="shell-button"
                type="button"
                disabled={loading()}
                onClick={() => {
                  void refreshStatus();
                }}
              >
                Refresh
              </button>
            </div>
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

          <Show when={!error() && loading() && !status()}>
            <div class="status-message" aria-live="polite">
              Checking status
            </div>
          </Show>

          <Show when={!error() && status()}>
            {(snapshot) => (
              <ul
                class="status-list"
                aria-label="Kernel status checks"
                aria-live="polite"
              >
                <For each={snapshot().checks}>
                  {(check) => (
                    <li class={`status-row status-row--${check.state}`}>
                      <span class="status-dot" aria-hidden="true" />
                      <span class="status-check-name">{check.name}</span>
                      <span class="status-check-detail">{check.detail}</span>
                    </li>
                  )}
                </For>
              </ul>
            )}
          </Show>
        </section>
        <SurfaceHost />
        <OverlayHost />
      </main>
    </div>
  );
}

interface StatusSummaryProps {
  status: KernelStatus | undefined;
  loading: boolean;
}

function StatusSummary(props: StatusSummaryProps) {
  return (
    <div class="status-summary">
      <Show
        when={props.status}
        fallback={<span>{props.loading ? "Checking" : "Not connected"}</span>}
      >
        {(snapshot) => (
          <>
            <span
              class={`status-badge status-badge--${snapshot().healthy ? "pass" : "fail"}`}
            >
              {snapshot().healthy ? "Healthy" : "Unhealthy"}
            </span>
            <span>{snapshot().checks.length} checks</span>
          </>
        )}
      </Show>
    </div>
  );
}

function statusErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Unable to read local branespace status.";
}
```

- [ ] **Step 2: Verify typecheck catches no JSX or signal errors**

Run:

```sh
zsh -lic 'npm --prefix shell/web run typecheck'
```

Expected:

```text
command exits 0
```

- [ ] **Step 3: Verify production build**

Run:

```sh
zsh -lic 'npm --prefix shell/web run build'
```

Expected:

```text
vite build completes and writes ignored shell/web/dist/
```

- [ ] **Step 4: Commit Task 3**

Run:

```sh
git add shell/web/src/host/ShellRoot.tsx
git commit -m "Render local node status in web shell"
```

---

## Task 4: Browser And HTTP Integration Smoke

**Files:**

- Modify only if verification exposes a narrow bug:
  - `shell/web/vite.config.ts`
  - `shell/web/src/bridge/apiClient.ts`
  - `shell/web/src/bridge/statusClient.ts`
  - `shell/web/src/host/ShellRoot.tsx`
  - `shell/web/src/styles/layout.css`

- [ ] **Step 1: Prepare local node smoke home**

Run:

```sh
.venv/bin/python -m branespace init --home /private/tmp/branespace-shell-smoke
.venv/bin/python -m branespace doctor --home /private/tmp/branespace-shell-smoke
```

Expected doctor output includes:

```text
Kernel status: healthy
  - activation preflight: pass (0 eligible, 0 blocked)
```

- [ ] **Step 2: Start Python HTTP server**

Run in a long-lived session:

```sh
.venv/bin/python -m branespace serve --home /private/tmp/branespace-shell-smoke --host 127.0.0.1 --port 8774
```

Expected:

```text
Uvicorn running on http://127.0.0.1:8774
```

- [ ] **Step 3: Start Vite dev server with proxy target**

Run in a second long-lived session:

```sh
zsh -lic 'BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev -- --port 5173'
```

Expected:

```text
Local: http://127.0.0.1:5173/
```

- [ ] **Step 4: Verify same-origin API proxy**

Run:

```sh
zsh -lic 'node -e "fetch(\"http://127.0.0.1:5173/api/v1/status\").then(r => r.json()).then(data => { console.log(data.healthy); console.log(data.checks.find(check => check.name === \"activation preflight\").detail); })"'
```

Expected:

```text
true
0 eligible, 0 blocked
```

If the command fails with local socket sandbox permissions, rerun the same command with escalation.

- [ ] **Step 5: Verify rendered shell in browser**

Use the Browser plugin or Playwright to open:

```text
http://127.0.0.1:5173/
```

Confirm:

- `branespace.ai` is visible;
- the product tagline is visible;
- `Local node` is visible;
- the health badge says `Healthy`;
- the status list includes `activation preflight`;
- no chat UI, model UI, memory UI, or 3D scene appears;
- there are no browser console errors.

- [ ] **Step 6: Stop both servers**

Stop the Vite and Python server sessions with `Ctrl-C`.

Then run:

```sh
lsof -nP -iTCP:5173 -sTCP:LISTEN
lsof -nP -iTCP:8774 -sTCP:LISTEN
```

Expected:

```text
both commands exit non-zero with no listener output
```

- [ ] **Step 7: Commit Task 4 fixes if any**

If Task 4 required code fixes, run:

```sh
git add shell/web/vite.config.ts shell/web/src/bridge/apiClient.ts shell/web/src/bridge/statusClient.ts shell/web/src/host/ShellRoot.tsx shell/web/src/styles/layout.css
git commit -m "Verify web shell status integration"
```

If Task 4 required no code changes, do not create an empty commit.

---

## Task 5: Final Verification And Review

**Files:**

- No planned file changes.

- [ ] **Step 1: Inspect branch diff**

Run:

```sh
git status --short --branch
git diff --stat main..HEAD
git diff --name-status main..HEAD
```

Expected:

```text
branch is clean
changes are limited to docs plan/spec, .gitignore, and shell/web
```

- [ ] **Step 2: Confirm non-goals by search**

Run:

```sh
rg -n "three|Three|WebSocket|EventSource|chat|model provider|memory|iframe|customElements|localStorage|indexedDB" shell/web/src shell/web/vite.config.ts shell/web/package.json
rg -n "branespace/assets/shell|CORSMiddleware|allow_origins" branespace tests
```

Expected:

- the first command exits `1` with no output when implementation non-goals are
  preserved;
- the second command exits `1` with no output when backend non-goals are
  preserved;
- no Three.js;
- no streaming;
- no chat/model/memory UI;
- no iframe or Web Component host;
- no browser durable state;
- no shell asset packaging;
- no backend CORS changes.

- [ ] **Step 3: Final verification commands**

Run:

```sh
zsh -lic 'npm --prefix shell/web run typecheck'
zsh -lic 'npm --prefix shell/web run build'
.venv/bin/python -m unittest discover -s tests
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pip check
git diff --check
```

Expected:

```text
typecheck exits 0
vite build exits 0
225 Python tests pass
Ruff passes
format check passes
pip check reports No broken requirements found
git diff --check exits 0
```

- [ ] **Step 4: Final code review**

Dispatch final review or perform review locally against the spec:

```text
docs/superpowers/specs/2026-06-13-blank-web-shell-design.md
```

Review must confirm:

- `shell/web` is source-only;
- browser calls are same-origin by default;
- Vite proxy is development-only;
- Vite uses `strictPort: true`;
- frontend status contract accepts `pass`, `warn`, and `fail`;
- shell has no durable frontend truth;
- shell does not import Python, plugins, SQLite, migrations, or runtime provider code;
- no backend changes were added;
- generated files are ignored;
- `package-lock.json` is committed;
- tests and builds are fresh after the final code change.

- [ ] **Step 5: Report completion with evidence**

Summarize:

- commits created;
- key files changed;
- frontend and Python verification results;
- manual browser/HTTP smoke result;
- non-goals preserved.

Do not claim completion unless every verification command in Step 3 passed after the last code change and all long-running server sessions have been stopped.
