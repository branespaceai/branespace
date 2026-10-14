# ADR-126: Separately Pinned Web Shell Artifact And Loopback Proxy Boundary

Date: 2026-08-20

## Status

Accepted

Owner-approved in-place amendment, 2026-10-15: new versioned release records
separate authenticated runtime-support bounds from exact qualification-host
observations. Legacy records retain exact-host admission. ADR-162 consumes this
policy at acquisition and installed startup; its browser authority is unchanged.

Amended by ADR-175 on 2026-10-05: the same verified Shell artifact and bounded
same-origin proxy may address an explicit temporary pre-Core setup profile before
normal Core is available. It is not another feature backend or a generic proxy
target. Normal runtime admission begins only after setup settlement and teardown;
artifact custody, loopback limits and ordinary Core authority remain unchanged.

Accepted on 2026-08-20 after the owner selected the separate-artifact option.

Amended by ADR-153 on 2026-08-29. The pinned trusted Shell may fetch exact
activated installed-plugin view assets through one bounded authenticated local
read operation and mount them only in its fixed opaque-origin sandbox. Those
bytes remain separately identified plugin runtime artifacts; they neither join
the trusted Shell artifact nor widen its loopback proxy into a generic asset or
remote-URL service.

Amended by ADR-162 on 2026-09-05. An installed home owns one persisted
OS-assigned `127.0.0.1` Shell port, a per-home single-runtime boundary, and
supervisor-retained Shell and internal Core listeners across bounded child
restart. The external Shell Origin remains stable while the private Core
address may change only across complete supervisor lifetimes. Exact artifact
custody, relative same-origin `/api` proxying, and the prohibition on CORS as
authority remain unchanged. Port conflict fails closed until explicit origin-
rebind recovery revokes old-origin bindings.

Builds on ADR-005, ADR-006, ADR-040, and ADR-042.

## Context

The Web Shell source lives under `shell/web`, and its production build can be
deterministic and content-hashed. Vite development serving is not an
ordinary-user topology, however, and the Core artifact does not currently own
or pin a frontend asset tree.

The browser also needs one exact Origin for both presenter binding and command
traffic. Serving assets from one process while calling Core directly across an
origin would introduce CORS as a security and support boundary. Embedding the
asset tree in Core would instead make every Core artifact and release process
own frontend dependencies, cache rules, browser compatibility, and SPA
routing.

The architecture admission gate is met. The real Web Shell requires a
non-development runtime; package identity, process topology, proxy trust, and
release compatibility are durable; separate, embedded, and deferred options
have different tradeoffs; no current ADR selects one; the choice is
feature-independent; and the owning Shell, HTTP, authority, and release
boundaries are known.

## Decision

The production Web Shell is a separately versioned and separately digest-pinned
artifact. It contains the audited built frontend asset tree and the minimal
Shell-owned loopback server needed to serve that tree and proxy Core. It is not
copied into the Branespace Core wheel or source distribution.

The supported runtime topology is exactly:

```text
browser
-> trusted Web Shell loopback Origin
-> relative same-origin /api
-> Shell-owned reverse proxy
-> one explicit Branespace Core loopback address
```

Direct browser-to-Core calls, CORS enablement, remote Core, a public CDN, and a
shared remote Shell host are outside this boundary.

### Artifact Identity

One Shell artifact identity commits to:

- the Shell source revision;
- the exact dependency lock and build command;
- the Node/npm build-tool coordinates;
- the built asset-tree digest;
- the Shell server source and runtime coordinate;
- the Web Shell integration-contract version; and
- the supported browser and operating-system envelope.

A compatibility lock or equivalent release record binds one exact Shell
artifact digest to compatible Core and plugin coordinates. A matching version
label, source tree, or development build is not a substitute for that digest.
Core and Shell may be released on different schedules, but an ordinary launch
must select an explicitly compatible pair.

Node, npm, and Vite are build-time tools. An ordinary user runs the pinned
Shell artifact without installing Node or starting a development server.

### Runtime Support (2026-10-15 amendment)

New versioned records bind a closed runtime-support profile to the exact Shell
artifact and Core compatibility tuple. Explicit OS/ABI bounds replace equality
with the qualification machine's OS version only for this new profile. Core,
Shell, plugin, interpreter and dependency bytes remain exact; CPU-specific native
artifacts remain distinct. Unknown or incomplete profiles fail closed. No user
setting may widen support, and existing v1 records keep exact-host semantics.

macOS and Windows profiles name supported version/build bounds; Windows client
and Server targets are distinct. Linux profiles additionally bind libc family,
minimum ABI and kernel bounds with native service requirements. glibc does not
imply musl support. Exact tested host, browser, hardware and build coordinates
remain evidence, not implicit admission rules. Build-host Node coordinates do
not impose runtime requirements. Browser support separately declares versions
and required features without changing pairing, renewal or same-origin authority.

Qualification must substantiate every claimed range and platform combination;
one container does not qualify desktop login. This amendment sets no numerical
support floors and confers no qualification or publication approval. ADR-175's
independent storage-adapter admission remains necessary. Acquisition, launch,
service and package channels consume the same support decision; an unsupported
host fails actionably without migrating/deleting data or substituting an artifact,
interpreter or database.

Exact-host rebuilding after every OS patch impedes background availability;
accepting any Python 3.14 host ignores native ABI and service requirements.
Authenticated, explicitly tested bounds keep both compatibility and artifact
identity reviewable without treating one observed machine as universal support.

### Shell Server Boundary

The Shell server:

- binds only to an explicit loopback address and port;
- accepts only an explicit loopback Core target;
- serves files only from its bounded artifact-owned asset root;
- rejects traversal, symlink escape, non-regular files, and unbounded reads;
- maps MIME types explicitly and supports `GET` and `HEAD` only for assets;
- serves host HTML and bootstrap metadata with `Cache-Control: no-store`;
- may serve content-hashed immutable assets with long-lived immutable caching;
- applies a bounded SPA fallback only to eligible navigation requests;
- proxies relative `/api` requests without changing method, body, query, or
  security-relevant headers; and
- shuts down without leaving a listener or child Core process behind.

The server never injects, persists, logs, or exposes the command bearer,
launch handoffs, presenter key, approval proof, secret-bearing body, or raw
authorization header. URL fragments remain browser-local and therefore never
reach either server. The proxy is transport, not command admission, identity,
permission, consent, provider routing, or durable truth.

The Shell process may start while Core is unavailable so irreducible recovery
UI can render. It must not substitute fake Core data or a second backend. Core
restart invalidates process-local authority and requires a fresh trusted launch
under ADR-042 and the governing Web presenter contract.

### Launch And Lifecycle

Local launch coordination starts or locates the exact Shell artifact, chooses
explicit loopback ports, starts Core with the exact serialized Shell Origin,
and gives the browser only Core's credential-bearing trusted launch URL. A
component may supervise both processes for usability, but the artifacts,
listeners, health, diagnostics, and shutdown remain distinct.

The Shell server does not download updates, acquire plugins, change Core
source roots, rewrite compatibility locks, or fall back to another artifact.
Failure to verify the selected artifact or compatibility coordinate fails
closed before trusted launch.

## Alternatives Considered

- **Embed an exact asset tree in Core.** This reduces the process count but
  makes the Core artifact and release own frontend dependency, cache, browser,
  and routing changes and conflicts with the current separate integration
  contract.
- **Continue using Vite.** This is useful for R&D but requires Node and a
  mutable development server at ordinary runtime.
- **Allow direct CORS calls to Core.** This adds an unsupported cross-origin
  authority surface and breaks the exact same-origin presenter topology.

## Consequences

The Shell has an explicit release and rollback identity, Core remains free of
frontend build contents, and ordinary browser traffic stays same-origin. The
cost is one additional local process and a compatibility coordinate that must
be built, verified, supervised, and diagnosed deliberately.

This decision does not publish a marketplace, public frontend SDK, dynamic
frontend package format, remote topology, auto-updater, installer format, or
release qualification. Those require separate contracts and evidence.
