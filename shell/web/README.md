# branespace Web Shell

This is the browser Web Shell source for branespace.ai.

The Web Shell is a human-facing operating shell over one trusted local
Branespace node. It is a presentation and typed-intent surface—not the kernel,
the Python package, backend plugin authority, or durable truth.

## Current R&D candidate

The current candidate preserves the original status, permission, audit,
recovery, and fixed capability-probe controls and adds:

- synchronous pre-render capture and erasure of both one-use launch handoffs;
- closure-owned command bearer and non-extractable presenter HMAC key custody;
- a closed catalog of audited, bundled, same-realm frontend modules;
- independent lazy Agentic view instances with bounded load, mount, and
  disposal behavior;
- one exact model-only Agent Run adapter backed by Core runtime, provider
  options, submission, event, and inspection routes;
- reload-safe lifecycle inspection reconstructed from Core events while goals
  and model output remain transient;
- a host-owned System surface for plugin phase inspection, plugin-settings
  whole-document compare-and-swap, and exact contract-profile inspection;
- an optional late-bound spatial presentation with selectable semantic
  satellites, inspector, deterministic helix/sphere layouts, keyboard
  orbit/zoom controls, full-mode DOM restoration, and a narrow-screen semantic
  object list.

This remains an R&D candidate, not a production-qualified frontend. The current
spatial implementation is the dependency-free DOM/CSS fallback. A pinned
Three.js/WebGPU renderer, device-loss rehearsal, real-browser conformance, and
production asset serving are still open work. Spatial coordinates, selection,
camera-like transforms, tabs, and open views are memory-only presentation
state.

Bundled native modules execute in the Shell's JavaScript realm and are part of
its trusted computing base. They are not sandboxed. There is no public
frontend-package manifest, arbitrary dynamic module URL, marketplace, stable
frontend SDK, remote-Core topology, or supported CORS topology.

The System surface reports backend lifecycle phases separately:

```text
source discovered -> installed -> enabled -> activated -> runtime loaded
```

It does not invent Web authority for lifecycle mutations that Core currently
admits only from the local CLI. Settings edits require redeemed command
authority and the exact activated settings schema; secrets remain references,
never settings values. Profile identities are contract semantics, not a
universal saved-profile store, so the current profile UI is deliberately
read-only.

## Development

From the repository root, initialize a stable development home once:

```sh
python -m branespace init --home "$HOME/.branespace-dev"
python -m branespace doctor --home "$HOME/.branespace-dev" --plugin-source-root plugins
```

Start the local branespace HTTP node:

```sh
python -m branespace serve \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins \
  --host 127.0.0.1 \
  --port 8774
```

Install Node dependencies once, then start the Web Shell in another terminal:

```sh
npm --prefix shell/web install
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev
```

For the default read-only flow, open Chrome at `http://127.0.0.1:5173/`.

As an alternative handoff flow, stop the Python server above and restart it
with a trusted launch URL while the Web Shell dev server is already running:

```sh
python -m branespace serve \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins \
  --host 127.0.0.1 \
  --port 8774 \
  --shell-url http://127.0.0.1:5173/
```

Open the printed `Trusted Web Shell launch URL`. It contains two short-lived,
one-use handoff codes in the URL fragment. The irreducible bootstrap erases the
complete fragment before rendering or network access, redeems command authority
first and presenter material second, and never places the resulting bearer or
key in browser storage or contribution contexts.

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

Then open the trusted launch URL and inspect the capability probe panel. The
shell first checks authenticated local HTTP readiness for the fixed probe. When
readiness reports `ready`, click `Invoke` and inspect the result. The shell does
not install, enable, activate, or grant plugins over HTTP.

The Agentic workspace never substitutes fake providers when Core has no active
provider. A usable run requires one active handled `agent.run` provider, one
active handled `model.infer` provider, and at least one available model from the
selected provider's protected options projection. Every submission receives a
fresh private idempotency key. A lost or ambiguous response locks that view and
is not automatically retried.

The browser calls same-origin `/api/v1/status`; Vite proxies `/api` to
`BRANESPACE_API_TARGET` during development. This variable is read by
`vite.config.ts`, not by browser runtime code, so it does not need a `VITE_`
prefix.

Vite uses port `5173` with `strictPort: true`. If the port is already occupied,
stop the old dev server or pass a different port explicitly:

```sh
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev -- --port 5174
```

## JetBrains / PyCharm

Use two run configurations:

1. Python module configuration:
   - Name: `branespace serve for web dev`
   - Module: `branespace`
   - Parameters:
     `serve --home /Users/<you>/.branespace-dev --plugin-source-root plugins --host 127.0.0.1 --port 8774`
   - Working directory: repository root
   - Environment: `PYTHONUNBUFFERED=1`

2. npm configuration:
   - Name: `start web dev`
   - `package.json`: `shell/web/package.json`
   - Command: `run`
   - Script: `dev`
   - Environment: `BRANESPACE_API_TARGET=http://127.0.0.1:8774`

Run the Python configuration first, then the npm configuration.

## Verification

Focused frontend checks are:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run test:interaction
npm --prefix shell/web run build
```

These checks are R&D evidence only. They do not qualify browser behavior,
production packaging, or a release candidate.

## Packaging boundary

`npm run build` produces deterministic content-hashed assets from the current
lockfile, but Vite development serving is not the ordinary-user runtime
topology. The durable release choice between an exact Core-embedded asset tree
and a separately pinned Shell artifact remains intentionally unresolved. Do
not copy `dist` into Core or freeze a serving contract without the architecture
admission and explicit ownership decision for that boundary.
