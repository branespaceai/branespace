# ADR-047: Permission Grant Audit Inspection Boundary

Date: 2026-06-26

## Status

Proposed

## Context

ADR-010 introduced durable permission grants as local-node policy state.
ADR-024 made grant creation a CLI-only command admitted from `local.cli`.
ADR-045 added the first high-risk permission-gated dogfood path. ADR-046 then
added explicit active/revoked grant lifecycle state and CLI-only revocation.

The current retained permission grant registry now answers the effective-state
question:

```text
Is this caller + capability + risk tuple currently active or revoked?
```

It does not answer the audit-history question without using raw event
inspection:

```text
What grant and revoke lifecycle transitions happened, in what order, and who
recorded them?
```

ADR-046 intentionally preserved the event ledger as the durable source of truth:

```text
kernel.permission.granted
kernel.permission.revoked
```

The next security-positive boundary should make those lifecycle events
inspectable through a typed, bounded, metadata-only read model. That provides a
stable diagnostic surface before branespace adds browser permission UX, HTTP
permission mutation, external provider plugins, marketplace trust, or richer
policy controls.

This remains separate from:

- permission grant or revoke mutation;
- HTTP permission mutation;
- Web Shell grant/revoke UI;
- permission prompts;
- provider routing or invocation;
- capability invocation traces;
- raw generic event inspection;
- projection tables;
- background expiration or retention workers;
- secrets, settings, marketplace trust, sandboxing, or frontend work.

## Definitions

A **permission grant audit inspection** is a read-only typed view over existing
permission lifecycle events in the event ledger.

A **permission grant audit entry** is a parsed, schema-bounded view of either:

```text
kernel.permission.granted
kernel.permission.revoked
```

A **valid audit entry** is a grant or revoke event whose payload conforms to
the current permission lifecycle event schema.

An **invalid audit entry** is a grant or revoke event whose type matches a
permission lifecycle event but whose payload cannot be parsed safely. Invalid
entries are ledger diagnostics. Inspection must report them without exposing
raw payloads.

## Options Considered

### Option A: Keep Using Generic Event Inspection

Do not add a permission-specific audit read model. Developers can inspect raw
events and filter for permission event types.

This keeps the surface area smallest, but it encourages callers and future UI
surfaces to depend on raw event payload structure. It also leaves a
security-sensitive lifecycle without a stable diagnostic contract.

### Option B: Add Read-Only Typed App-Service And CLI Audit Inspection

Add a transport-neutral app-service query that reads only permission grant
lifecycle events from the event ledger, parses them into DTOs, and exposes a
CLI diagnostic command.

This gives the permission lifecycle a typed audit boundary while remaining
read-only. It does not load plugins, invoke providers, inspect source roots,
mutate grant state, or expose raw event payloads.

### Option C: Add Read-Only HTTP Audit Inspection Now

Expose the audit read model through local HTTP immediately.

This is likely useful later, but it creates a browser-accessible permission
audit API before the CLI/app-service shape has been proven. The first slice
should match the ADR-036 trace pattern: prove the transport-neutral and CLI
contract first, then add HTTP through a separate ADR if needed.

### Option D: Add A Permission Audit Projection Table

Create a query-optimized table over grant/revoke lifecycle events.

This is premature. A projection table would require migration, rebuild and
backfill semantics, consistency rules, and schema evolution policy. The event
ledger already contains the authoritative lifecycle facts, and a bounded direct
read is sufficient for the first audit boundary.

## Decision

Use Option B.

Add a read-only permission grant audit inspection boundary.

The app-service query belongs in the existing permissions service package:

```text
branespace/app/services/permissions/audit_queries.py
```

The existing `commands.py` remains the narrow grant/revoke mutation path.
Existing `queries.py` remains current retained grant-state inspection.
`audit_queries.py` becomes the narrow lifecycle event-history read path.

The first public query is:

```python
list_permission_grant_audit_entries(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = 50,
    caller_plugin_id: str | None = None,
    capability_name: str | None = None,
) -> PermissionGrantAuditListResult
```

The query reads only existing event ledger rows of type:

```text
kernel.permission.granted
kernel.permission.revoked
```

It must not create a home or database. It must not inspect source roots,
validate plugin lifecycle state, load runtime modules, route providers, invoke
handlers, mutate permission grants, append events, mutate settings, create
jobs/runs/moves, reserve idempotency, or touch HTTP/Web Shell command
authority.

## Query Semantics

The query resolves the local home path without initializing it, derives the
SQLite database path, and returns a deterministic unavailable result when the
database is missing or unreadable.

Pagination is ledger-sequence based:

- `after_sequence` defaults to `0`;
- `after_sequence` must be a non-negative integer;
- `limit` defaults to `50`;
- `limit` must be between `1` and `100`;
- results are ordered by ascending event sequence.

Filters are optional and metadata-only:

- `caller_plugin_id`;
- `capability_name`.

The first query deliberately does not filter by actor, source, risk class, or
event action. Those filters can be added later if real inspection use requires
them.

The list result includes:

- resolved app home;
- `database_error`;
- `after_sequence`;
- `limit`;
- filter echoes;
- `returned_count`;
- `invalid_entry_count`;
- valid audit entries;
- invalid audit entry diagnostics.

Database read errors are inspection results, not crashes, unless the caller
provided invalid arguments. Invalid argument errors raise `ValueError` and CLI
commands return non-zero.

## Audit Entry Shape

The inspection result must expose typed metadata fields, not raw event payloads.

A valid audit entry includes:

- event sequence;
- event id;
- actor id;
- event source;
- created timestamp;
- action: `granted` or `revoked`;
- caller plugin id;
- capability name;
- risk class.

The inspection layer must not expose or reconstruct:

- raw caller payloads;
- provider response data;
- command authority tokens;
- idempotency keys;
- request headers;
- handler callables;
- handler names;
- module names;
- source paths;
- tracebacks;
- locals;
- settings values;
- secret values;
- raw event payload JSON.

The first implementation supports the existing grant/revoke event payload shape
with:

```json
{
  "caller_plugin_id": "ai.branespace.example.caller",
  "capability_name": "example.capability.invoke",
  "risk_class": "high"
}
```

Unknown or malformed payloads are invalid audit entries for this slice.

## Invalid Audit Entries

An invalid audit entry must not abort the entire inspection result.

For each invalid permission lifecycle event, return only bounded diagnostics:

- sequence;
- event id;
- created timestamp;
- event type;
- error string from host validation.

Do not include malformed payloads, partial payload fields, raw JSON, or event
metadata beyond the bounded diagnostic fields above.

## CLI Shape

Add a read-only CLI subcommand:

```sh
branespace permission-grants audit \
  --home ~/.branespace \
  [--after-sequence 0] \
  [--limit 50] \
  [--caller-plugin-id ai.branespace.example.caller] \
  [--capability-name example.capability.invoke]
```

The CLI output should be compact and deterministic. Each entry should show:

```text
sequence: 123
event_id: ...
created_at: ...
actor_id: local-user
source: local.cli
action: revoked
caller_plugin_id: ai.branespace.example.caller
capability_name: example.capability.invoke
risk_class: high
```

If the database is missing or unavailable, the command should report the
diagnostic result without creating local state. Invalid arguments return a
non-zero exit code.

This command is read-only. It is not a grant or revoke command, and it must not
share mutation code paths except for importing stable event type constants or
domain validation helpers.

## HTTP And Web Shell

This ADR does not add HTTP permission grant audit inspection.

HTTP may add a read-only audit endpoint later through a separate ADR once the
transport-neutral result shape is proven. That later ADR should consider
whether the permission audit history is safe and useful for browser-accessible
surfaces, what filters are allowed, and how it composes with any future
permission UX.

This ADR does not add Web Shell controls or Web Shell audit display.

Architecture tests should continue to guard against Web Shell grant/revoke
controls and HTTP grant/revoke mutation.

## Placement

The boundary should follow existing package rules:

- `kernel/domain` may define permission audit entry validation helpers if
  useful, but it must not import app, data layer, surfaces, or HTTP.
- `data_layer/sqlite/events` owns bounded event-ledger reads.
- `app/services/permissions/audit_queries.py` owns transport-neutral audit
  composition and DTO construction.
- `app/cli/main.py` formats CLI output only.
- `surfaces/http`, `app/server`, and `shell/web` are unchanged by this ADR.

The query may reuse a generic bounded event read helper from the SQLite event
store. If the current helper cannot read multiple event types in ledger order,
add a bounded helper under `branespace/data_layer/sqlite/events` rather than
loading all events in memory or placing SQL in app services.

## Security And Privacy

The audit inspection is read-only but still security-sensitive.

It must preserve the ADR-046 event contract that permission lifecycle events are
metadata-only. It must not expose raw event payloads, malformed payloads, secret
values, local file paths, handler internals, request headers, idempotency keys,
or provider payload/response data.

The read boundary must be bounded by `limit` and ledger sequence. It should be
deterministic and safe to use as a local diagnostic command.

The existence of this audit command must not imply permission to expose
grant/revoke mutation through HTTP, Web Shell, plugins, or runtime provider
APIs.

## Consequences

Positive consequences:

- Permission grant lifecycle history becomes inspectable without raw event
  coupling.
- ADR-046's retained current-state registry remains separate from the event
  ledger truth.
- Future permission UX has a stable audit read contract to build on.
- Local diagnostics can explain grant, revoke, and re-grant sequences.

Tradeoffs:

- One more read model and CLI command must be maintained.
- HTTP audit visibility is deferred, so browser-based diagnostics still cannot
  inspect permission lifecycle history through a typed endpoint.
- Direct event-ledger reads may be less efficient than a future projection, but
  they keep the first boundary smaller and avoid migration complexity.

## Non-Goals

This ADR does not add:

- grant or revoke mutation;
- HTTP grant/revoke mutation;
- HTTP audit endpoint;
- Web Shell grant/revoke controls;
- Web Shell audit UI;
- permission prompt UX;
- marketplace trust or provider reputation;
- provider routing changes;
- real provider plugins;
- settings or secrets changes;
- background workers, TTLs, expiration, or cleanup;
- durable projection tables;
- generic event browser changes;
- raw payload or secret inspection.

## Acceptance Criteria

1. `branespace permission-grants audit` lists grant and revoke lifecycle events
   in ascending ledger sequence.
2. The audit query supports `after_sequence`, `limit`, `caller_plugin_id`, and
   `capability_name`.
3. Grant, revoke, and re-grant history for the same tuple is visible as three
   ordered audit entries.
4. Missing or unreadable databases produce bounded diagnostic results without
   creating homes or databases.
5. Invalid permission lifecycle event payloads are reported as invalid audit
   diagnostics without exposing raw payloads.
6. CLI output does not include secrets, raw event payload JSON, request headers,
   idempotency keys, provider payloads, provider responses, handler names,
   module names, local source paths, tracebacks, or locals.
7. The read path does not mutate permission grants, append events, load runtime
   plugins, invoke providers, create jobs/runs/moves, or reserve idempotency.
8. Architecture tests guard that HTTP still has no permission grant/revoke
   mutation and Web Shell still has no permission grant/revoke controls.
9. No HTTP audit endpoint or Web Shell audit display is added by this ADR.

## Follow-Up Work

Likely follow-up ADRs:

- read-only HTTP permission grant audit inspection;
- permission UX/user-intent design for Web Shell;
- permission prompt and recovery model;
- grant expiration or scoped/time-bounded grants;
- durable audit projection tables if direct event reads become insufficient.
