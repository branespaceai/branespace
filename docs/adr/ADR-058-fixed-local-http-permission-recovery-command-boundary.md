# ADR-058: Fixed Local HTTP Permission Recovery Command Boundary

Date: 2026-06-29

## Status

Accepted

## Context

ADR-053 defined permission prompt concepts, promptability criteria, conceptual
prompt lifecycle state names, and recovery semantics without adding prompt
behavior, persistence, recovery commands, HTTP prompt routes, Web Shell
controls, or mutation.

ADR-054 added the first executable promptability projection for the fixed
permission-gated dogfood path:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
source_surface: local_http
diagnostic_source: local_http_capability_invocation_preflight
```

ADR-055 exposed that projection through one authority-verified local HTTP read
endpoint. ADR-056 displayed that diagnostic in the Web Shell as read-only
status.

ADR-057 added one fixed trusted CLI recovery command:

```sh
branespace permission-prompts recover-system-gate
```

That command is intentionally CLI-only. It gates mutation on current
promptability and delegates durable state change to the permission grant
lifecycle for the fixed system permission gate subject. It deliberately did
not add HTTP recovery, Web Shell recovery controls, prompt persistence, prompt
ids, retry, replay, idempotency reservation, request envelopes, provider
invocation, or generic recovery.

The next smallest step is to admit one fixed local HTTP recovery command,
still without browser recovery UX. The Web Shell already has local command
authority handoff and can use that authority for the fixed provider probe
invocation, but browser permission mutation remains out of scope until a
separate ADR designs user intent, trust presentation, confusion resistance,
audit, and disabled-state behavior.

## Options Considered

### Option A: Pause After Trusted CLI Recovery

Keep recovery available only through the trusted CLI command from ADR-057.

This is lowest change and remains architecturally clean. It also leaves the
Web Shell promptability display with no local HTTP recovery contract to
exercise later.

### Option B: Add Fixed Local HTTP Recovery Command

Add one authority-verified local HTTP `POST` endpoint that recovers only the
fixed system permission gate subject after current promptability says it is
recoverable.

This is the chosen option. It proves the next command boundary without adding
browser controls, generic grant routes, prompt persistence, retry, replay,
provider invocation, or prompt lifecycle APIs.

### Option C: Add End-To-End Dogfood Verification Only

Add verification for:

```text
denied fixed invocation -> promptable -> trusted CLI recovery -> successful fixed invocation
```

This improves confidence, but it does not advance the local HTTP recovery
contract. It may be included as supplemental verification.

### Option D: Add Web Shell Recovery Control Now

Add a button next to the Web Shell promptability display that calls a recovery
route.

This is rejected. Browser recovery needs separate user-intent,
trust-presentation, confusion-resistance, disabled-state, and audit design.
The Web Shell remains read-only for recovery.

### Option E: Add Generic Permission Grant Or Recovery Endpoint

Expose a route that accepts caller plugin id, capability name, provider id,
risk class, payload, source surface, actor id, prompt id, request id, or source
roots.

This is rejected. It would turn a fixed dogfood boundary into a generic
permission management API before branespace has browser permission UX,
provider trust presentation, prompt persistence, generic promptability, or
broader authority design.

### Option F: Persist Prompt Records And Recover By Prompt Id

Persist prompt records and recover by durable prompt id.

This is rejected for this slice. Prompt persistence raises deduplication,
retention, expiration, privacy, identity, lifecycle, replay, and recovery
record questions. ADR-058 recovers from current bounded promptability facts,
not from a new prompt store.

### Option G: Require HTTP Idempotency For Recovery

Require `Idempotency-Key` and reserve a command idempotency row before the
grant lifecycle mutation.

This is rejected. The existing permission grant lifecycle already suppresses
duplicate active grants and explicitly reactivates revoked grants through one
durable state machine. Promptability changes immediately after successful
recovery, so response-level idempotency would require new recovery result
persistence for little value. ADR-058 adds no idempotency reservation and does
not consume `Idempotency-Key`.

## Decision

Use Option B.

Add one fixed local HTTP command:

```http
POST /api/v1/permission-recovery/system-gate
Authorization: Bearer <local shell command authority token>
```

The endpoint is authority-bearing because it may create or reactivate a
durable permission grant. It is not a prompt, prompt presentation, prompt
lifecycle API, permission approval API, denied-request retry, denied-request
replay, generic permission grant route, or Web Shell recovery UX.

The route binds no request body, no subject query parameters, and no `Idempotency-Key`.
It returns no command metadata in the HTTP response. It recovers only the fixed
system permission gate subject.

## Fixed Recovery Subject

ADR-058 recovers only:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
source_surface: local_http
diagnostic_source: local_http_capability_invocation_preflight
selected_risk_class: high
```

The HTTP request must not accept request-selected caller, capability, provider,
payload, risk, source surface, actor id, prompt id, request id, idempotency
key, source root, or recovery target controls that alter this subject.

## Authority And Command Admission

The route must require the existing local HTTP command authority verifier:

```http
Authorization: Bearer <token>
```

Missing, malformed, or invalid authority must reject before:

- home resolution;
- database access;
- grant reads;
- promptability inspection;
- runtime loading;
- source plugin discovery;
- command admission;
- durable grant lifecycle mutation;
- event append; or
- response projection that includes local state.

After authority is accepted, the app-service command admits only one fixed
command from `local.http`, such as:

```text
kernel.permission_recovery.recover_system_gate
```

Do not add `local.http` to the existing generic permission grant command:

```text
kernel.permission_grants.grant
```

The generic permission grant command remains trusted CLI only. ADR-058 admits
one fixed recovery command, not arbitrary HTTP permission grants.

## Request Contract

Allowed request data:

- `Authorization` header only.

Forbidden request data includes:

- `Idempotency-Key`;
- JSON request bodies;
- form bodies;
- query strings that alter behavior;
- caller plugin id;
- capability name;
- provider id;
- payload;
- risk class;
- source surface;
- actor id;
- prompt id;
- request id;
- source roots;
- grant status;
- promptability state;
- selected provider metadata;
- runtime controls;
- lifecycle controls;
- settings;
- secrets; and
- command origin.

Unexpected query parameters may be ignored by FastAPI's normal binding, but
they must not be reflected in the response or used to alter command behavior.
Unexpected request bodies must not be parsed, validated, echoed, persisted, or
used to derive authority or command behavior.

## Recovery Eligibility

Recovery may attempt mutation only when the immediately preceding
`inspect_system_permission_gate_promptability(...)` result is trustworthy and
matches the fixed subject:

- `promptability == "promptable"`;
- `selected_risk_class == "high"`;
- `effective_grant_state` is `absent` or `revoked`;
- `missing_subject_facts` is empty;
- caller and capability match the fixed system gate subject;
- selected provider metadata is known;
- there is no database diagnostic error;
- there is no grant-read diagnostic error;
- there is no runtime lifecycle or activation diagnostic error; and
- runtime and source failure counts are zero.

All other states are not recoverable. Active grants are not recoverable through
this command because there is no current denied promptable request to recover.

## Mutation Boundary

Recovery may mutate only by creating, reusing, or reactivating the fixed
durable permission grant through the existing permission grant lifecycle.

The implementation must preserve these rules:

- no direct SQL in `surfaces/http`;
- no new permission grant table;
- no second permission state machine;
- no generic local HTTP grant command;
- no broadening of `grant_permission(...)` or
  `PERMISSION_GRANT_COMMAND_POLICY` to arbitrary `local.http` subjects;
- no prompt events;
- no recovery events;
- no capability invocation traces;
- no request or response envelopes;
- no idempotency reservation;
- no provider handler invocation; and
- no denied-request retry or replay.

If implementation extracts a shared helper around the durable grant lifecycle,
that helper must remain internal to permission application services and must
not become a public generic HTTP grant function.

If state changes between promptability inspection and grant mutation, the
existing grant lifecycle result is reported. ADR-058 adds no alternate
recovery ledger, no prompt ledger, and no replay state.

## HTTP Semantics

For authorized requests with configured services:

- `200` with `recovery_state: "recovered"` when recovery creates or
  reactivates the fixed grant.
- `200` with `recovery_state: "not_recovered"` when current promptability is
  not recoverable.

Failures:

- `401` for missing, malformed, or invalid local HTTP command authority.
- `503` for missing authority verifier, missing recovery command wiring,
  missing authority scope if required by implementation, or unavailable
  app-service composition.
- `405` through normal routing for non-`POST` methods.

The route must not return raw tracebacks, local file paths, source roots,
request metadata, authority tokens, event payloads, grant rows, database
details, settings values, or secrets.

## Response Shape

The response includes bounded metadata equivalent to the existing recovery
result, minus local paths and CLI-only audit fields:

- `recovery_state`;
- `recovery_reason`;
- `caller_plugin_id`;
- `capability_name`;
- `selected_provider_id`;
- `selected_risk_class`;
- `promptability`;
- `promptability_reason`;
- `effective_grant_state_before`;
- `grant_status`;
- `granted_by`;
- `granted_at`;
- `already_granted`; and
- `reactivated`.

The response must not include:

- `app_home`;
- `command_name`;
- `command_origin`;
- plugin source roots;
- raw permission grant rows;
- raw event payloads;
- raw provider payloads or responses;
- command authority tokens;
- idempotency keys;
- request headers;
- request bodies;
- prompt ids;
- request ids;
- source paths;
- runtime module names;
- handler names;
- tracebacks;
- stack traces;
- handoff fragments;
- browser storage values;
- settings values; or
- secret values.

## Placement

Follow the existing HTTP command layering:

```text
branespace/app/services/permissions/recovery_commands.py
  fixed CLI recovery command, fixed local HTTP recovery command, and shared
  recovery eligibility helpers

branespace/app/services/permissions/commands.py
  package-internal durable grant lifecycle helper so local HTTP recovery does
  not duplicate SQL/data-layer composition

branespace/app/server/permissions.py
  app-service result to HTTP projection adapter

branespace/surfaces/http/contracts/permissions.py
  framework-neutral recovery projection and command protocol

branespace/surfaces/http/schemas/permissions.py
  Pydantic response schema

branespace/surfaces/http/routes/permissions.py
  POST route and authority verification

branespace/surfaces/http/contracts/services.py
  HttpServices recovery command slot

branespace/app/server/main.py
  server composition root wiring
```

Do not create a prompt route package, generic permission management service,
browser recovery bridge, Web Shell recovery panel, app/server recovery module,
database migration, or plugin-provided frontend surface.

## Architecture Guards

Architecture tests should verify:

1. ADR-058 exists and is accepted before implementation.
2. HTTP exposes exactly one `POST /api/v1/permission-recovery/system-gate`
   route.
3. No `GET`, `PUT`, `PATCH`, `DELETE`, generic recovery, generic grant, prompt
   lifecycle, retry, replay, idempotency, or Web Shell recovery surface exists.
4. Generic permission grant command policy remains CLI-only.
5. HTTP recovery app-service code does not invoke providers, append traces,
   reserve idempotency, create envelopes, append prompt/recovery events,
   create jobs/runs/branes/relations, or import top-level plugins.
6. Any extracted durable grant lifecycle helper is referenced only by the
   generic CLI grant command and the fixed recovery command implementation.
7. Web Shell exposes no recovery client, recovery panel, recovery button, or
   call to `/api/v1/permission-recovery/system-gate`.

## Consequences

The system gains the first fixed local HTTP recovery command boundary while
keeping browser recovery out of scope.

Promptability remains a conservative precondition, not authority. The local
HTTP command authority token permits the request to attempt the fixed recovery
command. It does not grant permission by itself, and it does not make the
denied request replayable.

Future ADRs may consider Web Shell recovery controls, prompt persistence,
generic recovery, or response-level idempotency only after separate authority,
user-intent, audit, privacy, lifecycle, and replay designs.
