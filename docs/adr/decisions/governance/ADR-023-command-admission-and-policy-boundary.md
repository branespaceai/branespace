# ADR-023: Command Admission And Policy Boundary

Date: 2026-06-21

## Status

Accepted

Amended by ADR-173 on 2026-10-05 for authenticated resource authority for managed reads and mutations, separate from the existing mutation admission gate.


Amended by ADR-174 on 2026-10-05 for the separately authenticated managed.http origin with explicit command descriptors; no wholesale exposure of local commands.

Amended by ADR-170 on 2026-09-25 for a locally paired remote channel route and
host-owned, route-bound single-use approval presenter. Existing grants remain
conjunctive; remote access and outbound disclosure require separate local
authorization. Local CLI and Web authority are not inherited or impersonated.

Clarified on 2026-07-14 to distinguish direct surface initiators from plugin
callers.

Clarified on 2026-09-27 with ADR-170 to distinguish outer command admission
from inherited provenance in already-authorized internal model operations.

## Context

Every local-node mutation needs an outer decision before it reaches domain
policy or operational effects:

```text
May this trusted composition path attempt this named mutation?
```

That decision is distinct from whether a plugin may request a capability,
which provider is bound, whether a permission grant matches, and whether work
should run synchronously or through durable execution. Queries are read-only
inspection and do not pass through command admission.

Without this boundary, CLI handlers, HTTP routes, plugin contexts, and future
surfaces could call mutation services with authority inferred from call-site
convention. A generic command bus would create the opposite problem by
centralizing domain behavior, durability, retry, and dispatch before those
requirements are shared.

## Decision

branespace uses a small, deterministic command-admission policy. It is an
outer gate for named mutations, not a command bus and not a capability
permission broker.

The kernel defines only abstract values:

- a command descriptor names a command and its allowed origins;
- a command request carries the trusted command name, origin, and bounded
  actor or caller identity needed by policy;
- a command decision is allowed or denied with a bounded reason; and
- unknown commands and unlisted origins are denied by default.

Application services own the concrete descriptors for the operations they
compose. An allowed decision applies only to the current attempt. It is not a
bearer token, durable grant, provider route, capability handle, or reusable
authorization result.

Caller and initiator are not synonyms. A plugin-to-plugin capability request
has a caller plugin whose active manifest requirement and grant can be proved.
A direct CLI or authority-verified HTTP command may instead have a host-authored
surface initiator. Such an initiator must not be represented by a fictitious
plugin id or silently admitted through plugin permission tables. A command may
define one-attempt direct-operator authority, but it must do so explicitly,
attribute it honestly, and grant no reusable or delegated capability.

## Trusted Origins

Command origin is host-authored composition data. Request bodies, query
parameters, plugin payloads, provider results, and browser code cannot select
or override it.

The current origin vocabulary is:

- `local.cli`, supplied by trusted CLI composition; and
- `local.http`, supplied by the local HTTP composition root after the
  command-authority checks governed by ADR-040.

Adding another origin requires an explicit authority boundary and explicit
command descriptors. In particular, the existence of plugin runtime code does
not imply a `plugin.runtime` command origin or give plugins a generic command
executor.

## Admission Order

Surface-specific authentication and bounded syntax decoding may precede
command admission. Once an application command has trusted origin and command
identity, admission must occur before operational effects, including:

- home or database mutation;
- write transactions;
- event, brane, relation, job, run, or move creation;
- plugin runtime import or provider execution;
- plugin lifecycle mutation;
- settings, connection, secret, or permission mutation; and
- external network, process, device, or physical-world effects.

Capability-specific authorities may impose an even earlier or stricter gate.
For example, ADR-116 requires its dedicated agent-run commands to reject before
payload processing and runtime work. A generic command decision cannot weaken
such a contract.

Denial is an ordinary application result or bounded application error. It must
not be translated into a domain mutation merely to record that the denied
attempt occurred.

## Separation From Capability Policy

Command admission and capability policy answer different questions:

```text
command admission
-> provider binding or routing
-> selected-provider permission or exact capability authority
-> payload and contract validation
-> provider execution
-> domain-specific durable facts
```

ADR-028 governs ordinary capability routing, admission, and readiness. A
command may be admitted while capability routing or permission is denied, and
a plugin may hold a capability grant while its current command origin remains
disallowed.

Risk is derived from the selected active provider contract, never from command
origin or caller-supplied metadata. Dedicated exact-authority contracts may
further constrain ordinary grants.

### Origin in bound internal model operations

Private host-bound inference and embedding operations execute within the
authority of their admitted parent. Their executors and typed provider sinks
preserve a well-formed host-authored origin and require it to match the parent
invocation metadata; they do not maintain another list of admitted surfaces.
Origin is provenance here, never a grant or proof of parent admission.

The owning command or Run must establish authority before entering this path.
Exact caller, provider/model binding, registered risk, current grants and
parent-operation revalidation remain required under their existing contracts.
Malformed provenance, mismatched metadata or unavailable authority fails closed.
This clarification admits no new external command origin, public invocation
route or plugin-supplied authority. New external entry points still require
their own explicit admission boundary and command descriptors.

## Durable Facts And Idempotency

Accepted commands emit the durable facts owned by their domain. They do not
append a generic `kernel.command.executed` event merely because command
admission succeeded.

Command admission itself creates no command-attempt ledger. Idempotency,
retries, leases, and result replay are command-specific concerns. ADR-040, for
example, applies a bounded idempotency registry to externally submitted HTTP
capability invocation without turning that registry into event truth.

## Package Boundary

The kernel command-policy service must remain pure and must not import CLI,
HTTP, app services, SQLite, plugin runtimes, or provider implementations.
Transport-neutral application services compose command policy with domain
services and adapters. Inbound surfaces supply trusted origin and call one
application command; they do not bypass it to mutate stores or invoke
providers directly.

Plugins receive only narrowly defined, operation-scoped host actions accepted
by their governing contracts. They do not receive a service locator, raw event
store, database connection, permission mutator, or generic command dispatcher.

An HTTP transport may offer multiple typed operation commands under one API
namespace, and trusted shell code may wrap them in one client facade. This is
not a generic command bus: each operation-specific application service still
owns validation, binding, authority, effects, durability, and result semantics.

## Consequences

Every admitted mutation has an explicit command identity and trusted origin,
while queries stay outside the mutation gate. Capability routing, permission,
execution, durability, and transport authentication remain independently
testable. The cost is deliberate origin plumbing at each application command;
that friction prevents new surfaces from acquiring ambient write authority.
