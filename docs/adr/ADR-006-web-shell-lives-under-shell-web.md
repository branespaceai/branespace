# ADR-006: Web Shell Lives Under `shell/web`

Date: 2026-06-12

## Status

Accepted

## Context

branespace will need a browser frontend, but the frontend must not become the
application core. The existing architecture separates the durable local node
from inbound protocol surfaces such as HTTP. The browser experience needs an
equally explicit source location and vocabulary before Milestone 1 feature work
adds chat, scene, model, artifact, or settings surfaces.

## Decision

Browser frontend source will live under top-level `shell/web/`.

The Web Shell is the human-facing operating shell over the local branespace
substrate. It renders projections and emits user intent. It is not the kernel,
not the application core, and not durable truth.

The backend HTTP protocol surface remains under `branespace/surfaces/http/`.
Later production builds of the Web Shell may be packaged under
`branespace/assets/shell/`, but this ADR does not add those assets.

## Consequences

`shell/web/` is a future source boundary, not part of the Python package.

The shell must not know SQLite schemas, migration internals, Python service
internals, or plugin implementation modules.

The first Web Shell implementation should be a blank status shell. It should
not add chat UI, model calls, memory UI, Three.js, plugin frontend packages, or
frontend state that duplicates durable backend truth.
