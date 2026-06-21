# ADR-024: CLI Permission Grant Command Boundary

Date: 2026-06-22

## Status

Accepted

## Context

ADR-010 introduced durable local-node permission grants as explicit policy
state. The permission grant registry is currently readable through CLI and HTTP,
and the kernel `PermissionGrantService` can create grants when composed by
tests and internal setup code.

ADR-023 introduced command admission as the write-admission boundary for
local-node mutations. The first implementation gated plugin lifecycle commands
from `local.cli` only, while HTTP stayed read-only and plugin runtime received
no generic command executor.

The next useful mutation is permission grant creation. Without a CLI command,
local development and future capability experiments still need direct test
helpers or database setup to create explicit grants. However, this mutation
must not become a shortcut into capability routing, provider invocation,
settings writes, HTTP mutation, or plugin runtime command execution.

A permission grant is a local policy fact:

```text
caller plugin id + capability name + risk class -> explicit grant
```

It is not proof that a caller plugin is installed, activated, runtime-loaded,
or currently declaring the capability. It is not proof that an active provider
exists. It is not provider selection. The permission broker still decides
whether a future runtime capability request is allowed against active provider
descriptors and declared caller requirements.

## Options Considered

### Option A: Keep Grant Creation Internal Only

Continue creating permission grants only through tests or internal setup code.

This preserves the current surface area, but it leaves the durable grant
registry difficult to dogfood. It also delays applying ADR-023 command
admission to a second meaningful mutation.

### Option B: Add Registry-Only CLI Grant Creation

Add one CLI-origin command:

```text
kernel.permission_grants.grant
```

The command creates or reuses a durable grant for caller plugin id, capability
name, and risk class. It is admitted only from `local.cli`. It does not inspect
source roots, plugin lifecycle state, activation state, runtime-loaded state,
active providers, or routing bindings.

This gives branespace a practical local mutation while preserving the existing
separation between grants, activation, runtime providers, routing, and
invocation.

### Option C: Validate Grants Against Activated Or Runtime Provider State

Require the caller plugin and a matching provider to be activated or
runtime-loaded before a grant can be created.

This appears safer, but it collapses separate boundaries. ADR-010 made grants
local policy state. ADR-011 separated dependency satisfiability from runtime
routing. ADR-015 and ADR-016 derive active provider descriptors from runtime
registration. A grant command should not force those phases to be available or
stable before the local node can record policy intent.

## Decision

Use Option B.

Add a registry-only CLI permission grant command admitted only from `local.cli`.

The command descriptor is:

```text
kernel.permission_grants.grant
```

The command arguments are:

- caller plugin id;
- capability name;
- risk class;
- optional actor id.

The command records or reuses the existing durable permission grant keyed by
caller plugin id, capability name, and risk class. A new grant appends the
existing domain event:

```text
kernel.permission.granted
```

Repeated grant creation remains idempotent and appends no duplicate event.

The CLI supplies the trusted command origin:

```text
local.cli
```

The origin is branespace composition metadata, not caller-provided authority.

## Command Shape

The transport-neutral app-service command should have this shape:

```python
grant_permission(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: str,
    command_origin: str | None,
    actor_id: str | None = None,
) -> PermissionGrantCommandResult
```

The app-service command checks command admission before home resolution,
database path checks, SQLite connections, transactions, grant writes, or event
appends.

The command result should include:

- caller plugin id;
- capability name;
- risk class;
- granted by;
- granted at;
- whether the grant already existed.

The app-service command may detect `already_granted` by reading the exact grant
key before calling `PermissionGrantService.grant(...)`. The kernel grant service
contract does not need to change for this slice.

## CLI Shape

Add a subcommand under the existing permission grant group:

```bash
branespace permission-grants grant \
  --caller-plugin-id ai.branespace.example \
  --capability-name model.chat.infer \
  --risk-class high \
  --actor-id local-user
```

`--actor-id` is optional. When omitted, the persisted `granted_by` value remains
`null`, and CLI output should display `unknown`, matching the current grant
list output convention.

The command should print whether it created a new grant or found an existing
grant. It should remain boring, deterministic, and script-inspectable.

## Boundaries

This ADR does not add:

- HTTP mutating routes;
- HTTP authentication;
- CSRF or browser-origin policy;
- provider routing;
- provider invocation;
- runtime plugin command APIs;
- generic command dispatch;
- durable command attempt tables or events;
- settings writes;
- permission grant revocation;
- grant scopes or expiration;
- source catalog validation;
- plugin lifecycle validation;
- activation state validation;
- runtime-loaded provider validation;
- frontend or shell UI work;
- SQLite migrations.

HTTP remains read-only. Existing HTTP permission grant inspection continues to
use only read-only query services.

Plugin runtime contexts remain unchanged. No plugin receives
`execute_command(...)`, `append_event(...)`, a permission grant mutator, raw
stores, raw database connections, provider routers, or service locators.

## Error Handling

Missing or uninitialized home should fail without creating a database.

Missing, padded, or otherwise invalid command origin should be denied before
durable effects.

Invalid caller plugin id, capability name, risk class, or actor id should fail
cleanly and append no event.

Disallowed origins such as `local.http` should be denied before home resolution
or database access.

Repeated grants are successful idempotent operations and should not append a
second `kernel.permission.granted` event.

## Testing Requirements

The implementation should prove:

- `kernel.permission_grants.grant` is allowed only from `local.cli`;
- disallowed origin denies before durable writes;
- disallowed origin denies before uninitialized-home database creation;
- invalid risk class fails cleanly without durable writes;
- CLI grant creates one durable permission grant;
- CLI grant appends exactly one `kernel.permission.granted` event;
- repeated CLI grant is idempotent and appends no second event;
- CLI output reports whether the grant already existed;
- read-only HTTP permission grant inspection still works;
- HTTP still has no mutating route decorators;
- HTTP routes do not import permission grant command internals.

## Consequences

branespace gains a second real command-admitted mutation without opening HTTP
mutation or plugin runtime command execution.

The permission grant registry becomes easier to dogfood locally, while the
permission broker remains responsible for deciding future runtime capability
requests against active providers and declared caller requirements.

The command admission boundary becomes more useful without becoming a generic
command bus. The database remains unchanged because the existing permission
grant table and event ledger already model the durable facts for this slice.
