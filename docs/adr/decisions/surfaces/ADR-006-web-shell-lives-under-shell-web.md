# ADR-006: Web Shell Lives Under `shell/web`

Date: 2026-06-12

## Status

Accepted

Clarified on 2026-07-14 to distinguish plugin-contributed surface intent from
HTTP command authority.

Clarified on 2026-08-20 to classify first-run onboarding as a bundled trusted
Shell contribution rather than a backend lifecycle plugin or public frontend
package.

Amended by ADR-153 on 2026-08-29. An installed plugin may now contribute one
closed `view_types` declaration and verified local JavaScript/CSS artifact for
execution only in the host-owned opaque-origin iframe and closed record bridge.
Those bytes never enter the Shell realm, receive its bearer or transport, or
become a `bundled-trusted` contribution.

## Context

The browser experience needs a clear source and authority boundary so it does
not become the application core or a second store of durable truth.

## Decision

Browser frontend source lives under top-level `shell/web/`. It is outside the
Python package. Production builds may be packaged as application assets, but
the source boundary remains `shell/web/`.

The Web Shell is a human-facing operating shell over the local node. It renders
bounded projections and emits user intent through accepted surface contracts.
It is not the kernel, an application-service layer, a plugin runtime, or a
canonical data store.

Plugin-contributed UI may describe or render operations owned by that plugin,
but it does not mount arbitrary backend routes, receive the local HTTP bearer,
or call plugin runtime handlers directly. A component proposes typed intent to
trusted shell code; the shell resolves that intent to an accepted host-owned
HTTP command and presents any required binding or risk choice. The backend
derives command origin, authority, provider binding, and actor attribution.

The shell may expose one client-side invocation facade across multiple typed
HTTP commands. That ergonomic facade does not require a generic backend
`plugin_id + opaque payload` dispatcher. Backend commands retain their own
schemas, authority, idempotency, lifecycle, and provenance rules.

Backend HTTP remains under `branespace/surfaces/http/`. The shell must not know
SQLite schemas, migration mechanics, Python service internals, raw runtime
callables, or plugin implementation modules. Browser state may support
interaction, but it must not silently duplicate or override durable backend
truth.

A first-run onboarding experience that must exist before ordinary plugins are
installed may ship as an audited bundled frontend contribution in the Shell
TCB. Its transport-neutral workflow and recommendations belong in application
services, while every mutation still crosses its existing typed lifecycle,
connection, secret, settings, or contract-specific profile command. Calling
that bundled contribution an onboarding plugin in product UI does not make it
a backend plugin, let it install itself, admit a public frontend package
format, or give it bearer, presenter, vault, or generic command authority.

## Consequences

The shell can evolve independently while all authoritative behavior remains in
transport-neutral services and kernel-mediated contracts. This requires
explicit DTOs and projections, but prevents UI convenience from bypassing
lifecycle, capability, permission, and durability rules.
