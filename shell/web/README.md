# branespace Web Shell

This is the browser Web Shell source for branespace.ai.

The Web Shell is a human-facing operating shell over the local branespace node.
It is not the kernel, not the Python package, and not durable truth.

This first scaffold is mostly read-only. It calls `GET /api/v1/status`, renders
the local node status, and includes one fixed capability probe dogfood control
for `POST /api/v1/capability-invocations`. It does not implement chat, model
calls, memory UI, Three.js, plugin frontend packages, WebSocket/SSE, generic
backend mutations, or shell asset packaging.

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

Open the printed `Trusted Web Shell launch URL`. It contains a short-lived
one-time handoff code in the URL fragment. It never contains the command
authority token.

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

## Future Packaging

Production builds may later be copied into `branespace/assets/shell/` and served
by the Python HTTP surface. That packaging path is not part of this scaffold.
