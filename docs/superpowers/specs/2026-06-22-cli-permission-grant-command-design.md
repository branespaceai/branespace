# CLI Permission Grant Command Design

Date: 2026-06-22

Status: Draft for user review

Intended ADR: ADR-024

## Purpose

Add the next smallest mutating command after ADR-023: durable permission grant
creation from the local CLI.

The command records local-node policy intent for a caller plugin and capability
risk class. It does not prove that a capability is currently routable,
available, active, or invocable. Runtime capability requests still go through
active provider descriptors, provider selection, and the permission broker when
those paths exist.

## Decision Summary

Use a registry-only CLI permission grant command.

The first implementation should add one command descriptor:

```text
kernel.permission_grants.grant
```

The only allowed origin is:

```text
local.cli
```

The command creates or reuses a durable grant keyed by:

- caller plugin id;
- capability name;
- provider-declared risk class.

The command must not validate source manifests, lifecycle state, activation
state, runtime-loaded state, active provider availability, provider routing, or
capability invocation eligibility.

## Architecture

The existing `PermissionGrantService` remains the kernel use-case service for
grant creation. It owns the durable grant behavior and event append semantics:
new grants append `kernel.permission.granted`; repeated grants are idempotent
and append no duplicate event.

Add a transport-neutral app-service command composition point under:

```text
branespace/app/services/permissions/commands.py
```

That command composes:

- `SQLitePermissionGrantStore`;
- `SQLiteEventStore`;
- `SQLiteUnitOfWork`;
- `PermissionGrantService`;
- the ADR-023 command admission policy.

The CLI supplies the trusted origin `LOCAL_CLI_COMMAND_ORIGIN`. The command
origin remains branespace-owned composition metadata, not request payload
authority.

HTTP remains read-only. Existing HTTP grant inspection continues to call the
read-only permission grant query path only.

## Proposed App-Service API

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

The result should include:

- `caller_plugin_id`;
- `capability_name`;
- `risk_class`;
- `granted_by`;
- `granted_at`;
- `already_granted`.

The app-service command should detect `already_granted` by checking the grant
store for the exact key before calling `PermissionGrantService.grant(...)`.
That keeps the existing kernel service contract stable while giving CLI users
an inspectable idempotency result.

## Proposed CLI Shape

Add a subcommand under the existing permission-grant command group:

```bash
branespace permission-grants grant \
  --home "$HOME/.branespace-dev" \
  --caller-plugin-id ai.branespace.example \
  --capability-name model.chat.infer \
  --risk-class high \
  --actor-id local-user
```

`--actor-id` is optional. When omitted, the persisted `granted_by` value remains
`null`, and CLI output should display `unknown`, matching the current list
output convention.

Successful first grant output should be plain and inspectable:

```text
Granted permission: ai.branespace.example
capability: model.chat.infer
risk_class: high
granted_by: local-user
already_granted: no
```

Repeated grant output should make idempotency visible:

```text
Permission already granted: ai.branespace.example
capability: model.chat.infer
risk_class: high
granted_by: local-user
already_granted: yes
```

## Data Flow

```text
CLI args
-> CLI supplies local.cli origin
-> app-service command admission
-> resolve home
-> require initialized database
-> compose SQLite stores and unit of work
-> PermissionGrantService.grant(...)
-> permission_grants row if absent
-> kernel.permission.granted event if newly created
-> CLI result output
```

Command admission must happen before:

- `resolve_home(...)`;
- database path checks;
- opening SQLite connections;
- transactions;
- grant writes;
- event appends.

## Error Handling

Missing or uninitialized home should return a `PermissionGrantCommandError`
without creating a database.

Invalid `caller_plugin_id`, `capability_name`, `risk_class`, `actor_id`, or
`command_origin` should fail cleanly and append no event.

A disallowed origin such as `local.http` should be denied before home
resolution or database access.

Repeated grants are successful idempotent operations. They should not append a
second `kernel.permission.granted` event.

SQLite or store failures should be wrapped as `PermissionGrantCommandError`.
The command should not expose raw SQLite exceptions through CLI output.

## Boundaries

This design must not add:

- HTTP mutating routes;
- HTTP authentication or CSRF policy;
- provider routing;
- provider invocation;
- runtime plugin command APIs;
- generic command dispatch;
- durable command attempt tables or events;
- settings writes;
- permission grant revocation;
- grant scopes or expiration;
- source catalog validation;
- activation state validation;
- runtime-loaded provider validation;
- frontend or shell UI work;
- SQLite migrations.

The grant registry is local-node policy state. It is not a provider binding,
not a route selection, not a reusable command token, and not proof that a
future capability request will be allowed.

## Testing Requirements

The implementation should prove:

- `kernel.permission_grants.grant` is allowed only from `local.cli`;
- disallowed origin denies before durable writes;
- disallowed origin denies before uninitialized-home database creation;
- invalid risk class fails cleanly without durable writes;
- CLI grant creates one durable permission grant;
- CLI grant appends exactly one `kernel.permission.granted` event;
- repeated CLI grant is idempotent and appends no second event;
- CLI output reports `already_granted` accurately;
- read-only HTTP permission grant inspection still works;
- HTTP still has no mutating route decorators;
- HTTP routes do not import permission grant command internals.

## Follow-Up Work

Later ADRs may add grant revocation, grant scopes, expiration, local user
identity, HTTP mutation, browser-origin policy, provider routing, capability
invocation, or plugin-runtime command actions. Those should extend this design
deliberately rather than broadening the first CLI grant command.
