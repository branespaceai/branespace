# ADR-042: Local Shell Authority Token Handoff

Date: 2026-06-24

## Status

Accepted

Amended by ADR-175 on 2026-10-05 for a distinct native-authenticated pre-Core
setup grant. Its closed exchange returns only setup authority; it never returns
or becomes this ADR's ordinary Core command token or presenter authority. Existing
handoff and reattachment byte contracts remain unchanged, including the rule that
their exchange cannot inspect or mutate a home. Setup mutations have their own
ADR-175 command and custody boundary.

Amended in place on 2026-08-22 to admit one origin-scoped, generation-bound
Shell reattachment proof. The command bearer and presenter key remain
memory-only; only a distinct non-extractable reattachment signing key and its
non-authorizing selector may survive a browser reload.

Amended by ADR-162 on 2026-09-05. The existing v1 handoff and
generation-bound HMAC reattachment contracts remain byte-exact. The stable-
origin v2 path uses one explicit trusted launch for initial pairing, requires
ECDSA proof from a new non-extractable browser key and HMAC proof from the
temporary launch presenter over the same Core-generated opaque bytes, and
thereafter renews through the durable public-key binding without rotating the
private key. Ordinary `shell.open` never creates handoff authority; explicit
`shell.pair` does.

Amended by ADR-160 on 2026-09-06: only the exact pending OAuth callback gains a bearer exception after one-use state and required single issuer validation; existing handoff, browser binding and reattachment authority remain unchanged.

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

After the trusted Shell has also established its host-owned presenter session,
it may register one separate reattachment credential for that exact Shell
Origin, authority scope, presenter session, and host generation. Reattachment
is proof of continuity with that trusted browser Origin only. It rotates the
reattachment credential and returns fresh memory-only command and presenter
material; it is never accepted by an ordinary command, permission, approval,
or capability route.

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

The shell must not place the handoff code, command token, presenter-session
key, reattachment key bytes, or signed reattachment proof in local storage,
session storage, cookies, files, SQLite, settings, plugin state, events, logs,
or diagnostic output. The only reload-surviving browser material is one
non-extractable HMAC `CryptoKey` stored by trusted Shell code in its own
Origin-scoped IndexedDB record together with its opaque reattachment id and
bounded timestamps. Plugin UI cannot access that realm or record.

On reload or a later reopen against the same live Core generation, the Shell
may sign one fresh, bounded proof containing the exact reattachment id, Shell
Origin, nonce, and canonical issue/expiry timestamps. Core verifies the proof
under its process-local matching key, requires the configured exact Origin,
atomically consumes the record, creates a fresh presenter session, and returns
fresh command, presenter, and replacement reattachment material in one
`no-store` response. Trusted Shell code imports the replacement reattachment
key as non-extractable before replacing the old IndexedDB record and retains
the returned command bearer and presenter key only in page memory. A failed,
expired, replayed, malformed, wrong-Origin, or uncertain reattachment does not
retry, search sessions, invoke work, approve an effect, or return any secret.
Rotation retires the superseded presenter session and preserves its original
absolute expiry; browser reload does not extend trusted-session lifetime.

Server-generation loss invalidates every reattachment. Expiry, unavailable
IndexedDB/WebCrypto custody, or Core restart therefore requires a new
host-issued launch. Read-only requests do not receive the bearer token unless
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

The reattachment id is a selector, not authority. The non-extractable key is
distinct from both command and presenter material, is bound to the exact Shell
Origin and generation, and is rotated after every accepted proof. Possession
of its IndexedDB record cannot authorize a plugin, change a grant, approve a
presenter challenge, or mutate Core without first completing the exact
reattachment exchange. Ordinary HTTP command routes continue to accept exactly
the ADR-040 bearer and never the reattachment id, proof, or key.

## Package Boundary

The in-memory handoff and reattachment services belong in application
composition. The server creates and wires them; the HTTP adapter performs
narrow schema mapping; the shell performs redemption, proof signing, and
credential custody. The data layer and plugins are not involved.

## Consequences

The local shell can exercise authority-bearing commands and recover across a
browser reload without weakening ADR-040 or introducing accounts, bearer
storage, cookies, OAuth, a general token service, or durable Core authority.
The cost is a narrow Origin-scoped IndexedDB/WebCrypto dependency and a
one-use rotation protocol. A Core restart or expired/invalid browser proof
still requires a new trusted launch.
