# ADR-042: Local Shell Authority Token Handoff

Date: 2026-06-24

## Status

Accepted

## Context

ADR-040 requires a host-owned, process-local bearer token before a local HTTP
request may reach command admission. A trusted browser shell needs a bootstrap
path to receive that token without treating loopback reachability as authority
or exposing the token through frontend configuration, status, logs, or a
public token endpoint.

## Decision

The host gives one trusted shell launch a separate, high-entropy, short-lived,
single-use handoff code. The shell redeems that code for the existing
process-local command-authority token and retains the token only in memory.

The handoff code is bootstrap authority only. It is not:

- the command-authority token;
- accepted by command routes;
- a user identity or session;
- a permission grant or capability handle; or
- durable local-node state.

## Handoff Contract

Host composition creates the command-authority token, authority scope, and
handoff command in the same process. The initial implementation generates the
handoff code from 32 random bytes, keeps it in memory, and gives it a five
minute lifetime.

Redemption is atomic and thread-safe:

- a matching, unexpired, unused code returns the bearer scheme and authority
  token and consumes the code;
- a malformed or non-matching code is rejected;
- an expired code is rejected; and
- a consumed code cannot be redeemed again.

Comparison does not disclose partial matches. Failed results never carry the
token or other authority data.

The narrow exchange accepts only the handoff code. It does not accept command
origin, command payloads, plugin or provider ids, capability names,
idempotency keys, permission data, user identity, runtime controls, or
lifecycle controls.

The exchange is not a local-node command and does not use command admission.
Its only state change is consumption of the in-memory code. Redemption and
failure do not create or inspect a home, database, event, idempotency row,
permission grant, runtime, route, provider, job, run, or move.

## Trusted Launch Path

The development shell receives the code in a host-authored launch URL
fragment. A fragment is not sent in the HTTP request path or proxy metadata.
Trusted shell code:

1. reads the fragment;
2. attempts one redemption;
3. clears the fragment immediately with history replacement; and
4. keeps a returned authority token only in process memory.

The shell must not place the code or token in local storage, session storage,
IndexedDB, cookies, files, SQLite, settings, plugin state, events, logs, or
diagnostic output. Reloading the page loses authority and requires a new
host-issued handoff. Read-only requests do not receive the bearer token unless
their own accepted contract requires authority.

A packaged desktop shell may use another host-controlled bootstrap transport,
but it must preserve the same single-use, short-lived, non-durable,
non-plugin-accessible handoff and memory-only token rules.

## Security Boundary

No endpoint may return the command token merely because a caller can reach the
local server. The token must not be injected into a frontend build or ordinary
runtime configuration.

Plugins and provider handlers cannot read, generate, redeem, or influence
handoff codes through manifests, settings, runtime registration, lifecycle
hooks, capability invocation, or host context. The handoff code is never
accepted as a bearer token, and the bearer token is never accepted in place of
the handoff code.

Errors are bounded and contain neither secret. Server restart invalidates the
in-memory handoff; the command token follows ADR-040's process-local authority
lifecycle.

## Package Boundary

The in-memory handoff service belongs in application composition. The server
creates and wires it; the HTTP adapter performs narrow schema mapping; the
shell performs redemption and memory-only retention. The data layer and
plugins are not involved.

## Consequences

The local shell can exercise authority-bearing commands without weakening
ADR-040 or introducing accounts, durable sessions, refresh tokens, cookies,
OAuth, a general token service, or persistent browser authority. The cost is
intentional re-bootstrap after reload or restart.
