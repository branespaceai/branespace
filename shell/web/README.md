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
