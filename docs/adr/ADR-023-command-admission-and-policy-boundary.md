# ADR-023: Command Admission And Policy Boundary

Date: 2026-06-21

## Status

Accepted

Extended by ADR-116: `kernel.agent_runs.invoke`,
`kernel.agent_runs.authority.grant`, and
`kernel.agent_runs.authority.revoke` are dedicated commands admitted only from
`local.cli` for v1. Command admission precedes payload validation,
home/database access, runtime loading, grant reads, provider execution,
event/relation append, and lifecycle creation. No `local.http` or
`plugin.runtime` origin is admitted.

## Context

branespace now has an inert source plugin catalog, durable plugin lifecycle
state, activation, runtime loading, mounted runtime startup, a first narrow
plugin runtime host action, and a first repo-local system runtime probe plugin.

The next pressure point is mutation. The project already has transport-neutral
application commands for local CLI operations such as plugin installation,
enablement, disablement, and activation. HTTP remains read-only by architecture
test and by design. Future work will need mutating HTTP routes, plugin runtime
requests for durable work, capability invocation, settings writes, permission
grant mutation, and local shell actions.

Those future write paths must not grow as ad hoc route handlers, broad service
locators, generic event appenders, or private plugin calls. ADR-005 defined an
HTTP command as a validated, policy-gated mutation. ADR-009 and ADR-010 keep
permission grants as explicit local-node policy state. ADR-011 and ADR-015 keep
capability routing and active provider descriptors separate from dependency
satisfiability and grants. ADR-021 deliberately allowed only one fixed runtime
observation event instead of giving plugins a generic command or event API.

Before HTTP mutation or provider invocation exists, branespace needs a small
command admission boundary that answers one question:

```text
May this trusted local composition path attempt this named mutation now?
```

That question is related to, but different from:

- whether a plugin may request a capability;
- which active provider should satisfy a capability request;
- whether a user should be prompted for a permission grant;
- whether a durable job should later be scheduled;
- whether a provider should be invoked.

The boundary must preserve the project mantra:

```text
Small kernel. Durable events. Branes everywhere. Capabilities before actions.
Plugins before features.
```

## Definitions

A **command** is a validated, policy-admitted local-node mutation. Commands may
create durable state, append events, create jobs, create branes, create
relations, update settings, change plugin lifecycle state, grant permissions,
or request future capability work.

A **query** is read-only inspection. Query handlers must not pass through the
command admission boundary and must not mutate durable state.

A **command descriptor** is trusted branespace metadata for a command. It is not
caller input. A descriptor identifies the command and the origins allowed to
attempt it.

A **command origin** is supplied by the composition root or host context, never
by a request payload. Examples of future origins include:

- `local.cli`;
- `local.http`;
- `plugin.runtime`;
- `system.lifecycle`.

The first implementation should allow only `local.cli` for selected existing
plugin lifecycle commands.

A **command admission request** is the structured input to policy evaluation:

- command name;
- origin;
- actor id, if known;
- caller plugin id, if the origin is plugin runtime;
- bounded command-specific metadata needed for policy, if any.

A **command decision** is deterministic and inspectable:

- allowed or denied;
- reason;
- command name;
- origin.

An allowed decision is not a durable permission grant and must not become a
reusable bearer token. It is a local decision for one command attempt.

## Options Considered

### Option A: Reuse The Permission Broker For Commands

Extend `PermissionBroker` so every mutation is represented as a capability
request. Plugin installation, activation, settings writes, HTTP actions, and
future provider invocation would all become broker decisions.

This looks simple but collapses separate concepts. The current permission
broker answers whether a registered active plugin may request a named
capability from a selected or unambiguous active provider descriptor. It depends
on active provider descriptors, declared caller requirements, effective provider
risk, and durable permission grants.

Command admission has a different job. It must decide whether a local
composition path may attempt a mutation at all. A CLI plugin activation command
does not need active capability providers. A future HTTP settings write needs
origin/auth/CSRF/idempotency policy before it becomes a capability request.
Future plugin durable work requests may need both command admission and
capability policy, but neither subsystem should absorb the other.

### Option B: Add A Minimal Command Admission Policy Boundary

Introduce a small policy boundary for named local-node commands. The boundary
denies unknown commands and disallowed origins by default. Mutating application
services check command admission before opening write transactions, importing
runtime modules, appending events, or mutating durable state.

The first code slice gates only existing CLI plugin lifecycle mutations:

```text
kernel.plugins.install
kernel.plugins.enable
kernel.plugins.disable
kernel.plugins.activate
```

The only allowed origin in that slice is:

```text
local.cli
```

HTTP remains read-only. There is no generic command bus, durable command
attempt ledger, provider invocation, permission prompt, settings write path, or
frontend change.

### Option C: Build A Full Command Bus Now

Introduce a general command dispatcher with durable command attempt events,
idempotency keys, retries, HTTP POST routes, local authentication, origin and
CSRF enforcement, command result projections, and queue-backed execution.

This is likely directionally useful later, but it is premature now. A command
bus would pressure routing, queueing, worker supervision, idempotency semantics,
authorization, audit retention, and HTTP response contracts before the minimal
policy boundary is stable. It would also risk creating a second runtime next to
jobs, runs, moves, events, and plugin lifecycle services.

## Decision

Use Option B.

Introduce command admission as a small policy boundary, not a command bus.

The kernel may define abstract command policy primitives: command descriptors,
origins, admission requests, decisions, validation, and a deterministic policy
service. Concrete application command descriptors may be declared by
transport-neutral application services or app composition. The kernel must not
import CLI, HTTP, FastAPI, SQLite, plugin runtime modules, or application
composition code.

Application services that mutate local-node state must perform command
admission at the outer application-service boundary before performing
operational effects. Operational effects include opening write transactions,
appending events, importing plugin runtime modules, changing lifecycle state,
writing settings, granting permissions, creating jobs, or invoking providers.

For the first implementation, command admission applies only to the existing
transport-neutral plugin lifecycle commands used by the CLI:

```text
kernel.plugins.install
kernel.plugins.enable
kernel.plugins.disable
kernel.plugins.activate
```

Those commands are allowed only from `local.cli`.

Command origins are supplied by branespace composition code:

- CLI command handlers supply `local.cli`.
- Future HTTP route handlers would supply `local.http`.
- Future plugin host contexts would supply `plugin.runtime` and the current
  plugin id from branespace-owned delivery context.
- Future process lifecycle composition would supply `system.lifecycle`.

Request payloads, plugin code, browser clients, or provider descriptors must
not be able to choose or spoof a command origin.

Unknown command names are denied by default. Known commands are denied from
origins not explicitly allowed by their trusted descriptor. Denials should be
returned as ordinary application-service errors in the first slice; they should
not append durable command-denied events yet.

Accepted commands continue to emit their domain-specific durable events. For
example, an admitted plugin install command appends
`kernel.plugin.installed`, not a generic `kernel.command.executed` event.

## Relationship To Existing Policy

Command admission is separate from the permission broker.

The permission broker remains responsible for capability permission decisions
after a runtime capability request has a selected or unambiguous active provider
descriptor. It must continue deriving effective risk from provider descriptors,
not caller input.

Command admission does not select providers, route capabilities, grant
permissions, or invoke providers. A future plugin capability invocation may
flow through several explicit steps:

```text
command admission
-> capability routing
-> permission broker decision
-> provider invocation
-> durable event/job/run/move result
```

Those steps must remain separable and testable.

Durable permission grants remain local-node policy state. They are not command
descriptors and do not automatically authorize HTTP mutation, settings writes,
provider invocation, or plugin lifecycle commands.

## Relationship To HTTP

This ADR does not make HTTP mutating.

HTTP remains read-only until a later ADR explicitly designs at least:

- local authentication or another local authority model;
- browser origin and CSRF policy;
- idempotency requirements for retryable browser-origin writes;
- request and response semantics for failed policy checks;
- audit expectations for meaningful local-node mutations;
- route-specific command descriptors and allowed origins.

The existing architecture guard that prevents `POST`, `PUT`, `PATCH`, and
`DELETE` routes should remain until that later HTTP mutation ADR or
implementation slice replaces it with stricter route-level command-admission
tests.

Future HTTP routes must be thin mappings:

```text
decode request
-> validate schema
-> supply trusted origin from route composition
-> call one command boundary
-> encode response
```

HTTP route handlers must not import data-layer adapters, plugin runtime
modules, private feature plugins, provider implementations, or direct kernel
mutation services.

## Relationship To Plugins

Plugins must not receive a generic command executor in this slice.

`RuntimeRegistrationContext` remains descriptor-only. `AppLifecycleSignalContext`
retains only the narrow ADR-021 observation recorder. The first implementation
must not add:

- `context.execute_command(...)`;
- `context.append_event(...)`;
- raw event stores;
- raw database connections;
- raw app service containers;
- provider routers;
- permission grant mutation;
- settings writes;
- job/run/move request APIs.

Future plugin runtime commands should be added one host action at a time. Each
host action should supply the current plugin id from branespace-owned context,
use command admission with origin `plugin.runtime`, and then pass through the
relevant domain-specific policy or capability boundary.

## Idempotency And Audit

The first implementation should not introduce a durable command ledger.

Existing domain services already append durable events for accepted mutations,
such as plugin installed, plugin enabled, activation succeeded, activation
failed, plugin migration succeeded, and plugin migration failed. Those events
remain the canonical history for the domain facts they represent.

A later command-attempt ledger may be justified when branespace has mutating
HTTP, external channel ingress, retries, remote devices, or plugin-originated
commands that need request-level audit separate from domain facts. If added,
that ledger must be explicitly rebuildable or clearly classified as audit
history, not a replacement for domain events.

HTTP-origin commands will need idempotency keys or natural idempotency before
they are admitted. The first CLI-only slice may rely on existing command-level
idempotency where it already exists, such as repeated plugin install or grant
creation semantics.

## First Implementation Slice

After this ADR is accepted, the first code slice should:

- add command policy domain primitives and a deterministic policy service;
- add command descriptors for:
  - `kernel.plugins.install`;
  - `kernel.plugins.enable`;
  - `kernel.plugins.disable`;
  - `kernel.plugins.activate`;
- allow those descriptors only from `local.cli`;
- require the CLI composition path to supply `local.cli`;
- make the plugin lifecycle application command functions reject missing,
  unknown, or disallowed origins before mutating state;
- add tests proving direct app-service attempts without an allowed origin are
  denied and do not append events;
- keep all HTTP routes read-only;
- keep runtime loading, lifecycle delivery, and read-only inspection from
  executing commands;
- add architecture tests preventing HTTP route handlers from bypassing command
  services once mutating routes are introduced later.

The first implementation should not add a general command dispatcher. Each
existing application command may call the command policy service directly with
its own trusted descriptor. This keeps the command boundary explicit while
avoiding a premature framework.

## Testing Requirements

The implementation should prove:

- unknown command names are denied;
- known command names are denied from origins not listed on the descriptor;
- command origins must be non-empty, unpadded strings;
- command names must be non-empty, unpadded strings;
- plugin install/enable/disable/activate work from the CLI path with origin
  `local.cli`;
- the same plugin lifecycle app-service mutations are denied without the
  allowed origin and append no domain events;
- command denial happens before durable lifecycle state changes;
- command denial happens before activation imports runtime code or records
  plugin migration outcomes;
- HTTP still contains no mutating route decorators;
- HTTP route code does not import concrete command-policy internals directly
  from data-layer or plugin runtime modules;
- source discovery, activation preflight, runtime inspection, and read-only
  status checks remain side-effect-free.

## Consequences

branespace gets a real write-admission boundary without opening HTTP mutation
or plugin command execution.

The command policy stays small and testable. It introduces the missing
architectural distinction between:

- a local composition path being allowed to attempt a mutation;
- a plugin being allowed to request a capability;
- a router selecting a provider;
- a permission broker allowing a selected capability request;
- a worker executing durable jobs, runs, and moves.

The first implementation will require explicit origin plumbing through existing
CLI plugin lifecycle commands. That small friction is intentional: mutating
paths should not be callable accidentally from future surfaces without an
explicit policy decision.

The database remains low-entropy because no command-attempt table, command
projection, command outbox, or generic command event is added in this slice.

## Out Of Scope

This ADR does not implement:

- mutating HTTP routes;
- HTTP authentication;
- CSRF protection;
- browser-origin idempotency keys;
- permission grant mutation commands;
- settings writes or settings validation;
- provider routing;
- provider invocation;
- capability invocation APIs;
- plugin runtime command execution;
- generic plugin event appending;
- durable command attempt events or tables;
- command queues;
- retries or background worker supervision;
- jobs/runs/moves request APIs from plugins or HTTP;
- frontend or shell changes;
- real model, browser, filesystem, channel, robotics, or device actions.
