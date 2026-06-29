# Fixed Local HTTP Permission Recovery Boundary Design

Date: 2026-06-29

## Status

Draft for written review. Captures the proposed direction for ADR-058.

## Target ADR

ADR-058: Fixed Local HTTP Permission Recovery Command Boundary

## Goal

Add the first fixed local HTTP permission recovery command for the
permission-gated dogfood path.

The command should answer one authority-bearing question:

```text
If the fixed system permission gate denial is currently promptable, create or
reactivate the durable permission grant needed to recover it through a local
HTTP command boundary.
```

This must remain narrower than browser permission recovery. It should add a
fixed local HTTP command contract only. It must not add Web Shell recovery
controls, prompt persistence, prompt events, retry, replay, provider
invocation, request envelopes, response envelopes, capability invocation
traces, generic recovery, generic permission grant routes, settings mutation,
background workers, jobs, runs, branes, relations, or migrations.

## Current State

ADR-053 defined permission prompt concepts, promptability criteria, conceptual
prompt lifecycle state names, and recovery semantics without adding prompt
behavior, prompt persistence, recovery commands, HTTP prompt routes, browser
controls, or mutation.

ADR-054 added the first executable fixed promptability projection and exposed
it through a trusted CLI diagnostic:

```sh
branespace permission-prompts inspect-system-gate
```

ADR-055 exposed the same fixed promptability diagnostic through an
authority-verified local HTTP read endpoint:

```http
GET /api/v1/permission-promptability/system-gate
Authorization: Bearer <local shell command authority token>
```

ADR-056 displayed that diagnostic in the Web Shell as read-only status.

ADR-057 added one fixed trusted CLI recovery command:

```sh
branespace permission-prompts recover-system-gate
```

That command is intentionally CLI-only. It gates mutation on current
promptability and delegates the durable state change to the permission grant
lifecycle for the fixed system permission gate subject. It deliberately did
not add HTTP recovery, Web Shell recovery controls, prompt persistence,
prompt ids, retry, replay, idempotency reservation, request envelopes,
provider invocation, or generic recovery.

The Web Shell already has a local command authority token handoff and can use
that authority for the fixed system provider probe invocation. However, the Web
Shell still must not mutate permission state. ADR-058 should prove only the
local HTTP recovery command contract before any browser button or UX exists.

## Recommendation

Add ADR-058 as a fixed local HTTP permission recovery command boundary.

Use one endpoint:

```http
POST /api/v1/permission-recovery/system-gate
Authorization: Bearer <local shell command authority token>
```

The route binds no request body, no query parameters that affect the subject,
and no idempotency key. It recovers only the same fixed system permission gate
subject used by ADR-054 through ADR-057.

The command should:

1. verify local HTTP command authority before home, database, runtime, grant,
   promptability, or mutation work;
2. admit only a new fixed recovery command from `local.http`;
3. run `inspect_system_permission_gate_promptability(...)`;
4. refuse to mutate unless promptability is trustworthy and recoverable;
5. write only through the existing durable permission grant lifecycle for the
   fixed caller and capability;
6. return bounded recovery and grant metadata; and
7. require the denied capability request to be submitted again through the
   normal invocation path.

Do not broaden the generic permission grant command so that `local.http` can
grant arbitrary subjects. The HTTP command is recovery-specific, fixed-subject,
and promptability-gated.

## Options Considered

### Option A: Pause After Trusted CLI Recovery

Keep recovery available only through the trusted CLI command from ADR-057.

This is lowest change and remains architecturally clean. It also leaves the
Web Shell promptability display with no local HTTP recovery contract to
exercise later. The fixed dogfood subject is now narrow enough to admit one
local HTTP command boundary.

### Option B: Add Fixed Local HTTP Recovery Command

Add one authority-verified local HTTP `POST` endpoint that recovers only the
fixed system permission gate subject after current promptability says it is
recoverable.

This is the recommended option. It proves the next command boundary without
adding browser controls, generic grant routes, prompt persistence, retry,
replay, provider invocation, or prompt lifecycle APIs.

### Option C: Add End-To-End Dogfood Verification Only

Add tests or diagnostics proving this sequence:

```text
denied fixed invocation -> promptable -> trusted CLI recovery -> successful fixed invocation
```

This would improve confidence, but it does not advance the local HTTP recovery
contract. It can be included as supplemental verification, but it should not
replace the ADR-058 boundary if the goal is to prepare for future browser
recovery.

### Option D: Add Web Shell Recovery Control Now

Add a button next to the Web Shell promptability display that calls a recovery
route.

This is rejected. Browser recovery needs its own user-intent, trust
presentation, disabled-state, audit, confusion-resistance, and error
presentation design. ADR-058 should expose only the HTTP contract. The Web
Shell remains read-only for recovery.

### Option E: Add Generic Permission Grant Or Recovery Endpoint

Expose a route that accepts caller plugin id, capability name, provider id,
risk class, payload, source surface, actor id, prompt id, request id, or source
roots.

This is rejected. It would turn the fixed recovery boundary into a generic
permission management API before branespace has browser permission UX,
provider trust presentation, prompt persistence, generic promptability, or
broader authority design.

### Option F: Add Prompt Persistence And Recover By Prompt Id

Persist prompt records and recover by a durable prompt id.

This is rejected for this slice. Prompt persistence raises deduplication,
retention, expiration, privacy, identity, lifecycle, replay, and recovery
record questions. ADR-058 recovers from current bounded promptability facts,
not from a new prompt store.

### Option G: Require HTTP Idempotency For Recovery

Require `Idempotency-Key` and reserve a command idempotency row before the
grant lifecycle mutation.

This is rejected for ADR-058. The existing permission grant lifecycle already
suppresses duplicate active grants and reactivates revoked grants through one
durable state machine. Promptability also changes immediately after successful
recovery, which makes response-level idempotency awkward without persisting a
new recovery result. Adding idempotency now would create extra command state
for a fixed grant lifecycle mutation while still not allowing replay of the
denied request.

ADR-058 should explicitly choose no idempotency reservation and no
`Idempotency-Key` for this recovery command. A later ADR may add durable
recovery records or response replay if there is a concrete need.

## Resolved Review Decisions

ADR-058 should keep the route smaller than the generic HTTP capability
invocation command:

- no `Idempotency-Key`;
- no idempotency reservation;
- no command metadata fields in the HTTP response;
- no request body binding; and
- no extra app/server module.

The existing durable permission grant lifecycle is the only duplicate
suppression mechanism for this command. Active grants are already stable,
revoked grants are explicitly reactivated, and a recovered request must be
submitted again through the normal capability invocation path.

## Decision

Use Option B.

Add a fixed local HTTP command:

```http
POST /api/v1/permission-recovery/system-gate
Authorization: Bearer <local shell command authority token>
```

The endpoint is authority-bearing because it may create or reactivate a
durable permission grant. It is not a prompt, prompt presentation, prompt
lifecycle API, permission approval API, request retry, denied request replay,
generic permission grant route, or Web Shell recovery UX.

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
payload, risk, source surface, actor id, prompt id, request id, idempotency key,
source root, or recovery target controls that alter this subject.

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

After authority is accepted, the app-service command should admit only a new
fixed command, such as:

```text
kernel.permission_recovery.recover_system_gate from local.http
```

Do not add `local.http` to the existing generic permission grant command:

```text
kernel.permission_grants.grant
```

The generic permission grant command remains trusted CLI only. ADR-058 admits
one fixed recovery command, not arbitrary HTTP permission grants.

## Request Contract

The endpoint binds no body and no subject query parameters.

Allowed request data:

- `Authorization` header only.

Forbidden request data:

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
used to derive authority or command behavior. The route should not accept a
`Request` argument.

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

The implementation should preserve these rules:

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

If the implementation extracts a shared helper around the durable grant
lifecycle, that helper must remain fixed-subject or internal to the permission
application services. It must not become a public generic HTTP grant function.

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
  missing authority scope if required by the implementation, or unavailable
  app-service composition.
- `405` through normal routing for non-`POST` methods.

The route should not return raw tracebacks, local file paths, source roots,
request metadata, authority tokens, event payloads, grant rows, database
details, settings values, or secrets.

## Response Shape

The response should include bounded metadata equivalent to the existing
recovery result, minus local paths and CLI-only audit fields:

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
- `already_granted`;
- `reactivated`.

The response should not include `command_name` or `command_origin`. The fixed
route and authority boundary already define the command, and omitting constant
fields keeps the HTTP response smaller.

The response must not include:

- `app_home`;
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

branespace/app/services/permissions/dtos.py
  bounded recovery result DTO, reused or extended only as needed

branespace/app/services/permissions/commands.py
  extract a package-internal durable grant lifecycle helper so local HTTP
  recovery does not duplicate SQL/data-layer composition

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

## Relationship To Existing Commands

ADR-057's CLI command remains valid and CLI-only:

```sh
branespace permission-prompts recover-system-gate
```

ADR-058 should not replace it.

The existing generic grant command remains valid and CLI-only:

```sh
branespace permission-grants grant \
  --caller-plugin-id ai.branespace.system.permission_gate_probe_caller \
  --capability-name system.permission_gate_probe.observe \
  --risk-class high
```

ADR-058 should not make that generic command available through HTTP.

The existing capability invocation command remains the only local HTTP route
that may invoke provider handlers:

```http
POST /api/v1/capability-invocations
```

ADR-058 recovery must not invoke providers. After recovery, the original
denied capability request must be submitted again through the normal
capability invocation route or CLI path.

## Package Boundaries

- `kernel` may define command origin constants, command policy primitives,
  permission domain objects, and the permission grant lifecycle service.
- `data_layer` owns SQL and SQLite grant persistence.
- `app/services` owns the fixed local HTTP recovery composition and may use
  concrete adapters as existing app services do.
- `app/server` owns server composition and DTO-to-projection adaptation.
- `surfaces/http` owns inbound HTTP validation, authority verification, route
  shape, schema encoding, and service protocol invocation.
- `shell/web` must not change for ADR-058.
- top-level `plugins/` remains an inert source catalog and must not be
  imported.

The HTTP surface must not import `branespace.app`, `branespace.data_layer`,
`branespace.bootstrap`, or top-level `plugins`.

## Security And Privacy

The command is fixed but authority-bearing.

It must not:

- grant permission for arbitrary subjects;
- revoke permission;
- approve a request;
- create a prompt;
- persist prompt state;
- retry or replay a denied request;
- mutate plugin lifecycle state;
- append prompt, recovery, request, invocation, trace, job, run, brane,
  relation, settings, or secret events;
- reserve idempotency;
- create request envelopes;
- create response envelopes;
- invoke provider handlers;
- route providers based on request input;
- accept provider payloads;
- inspect or expose plugin source root request controls;
- mint, redeem, echo, persist, or display authority tokens;
- add Web Shell UI or controls;
- create jobs, runs, moves, branes, or relations; or
- touch settings or secrets.

Promptability remains a conservative precondition, not authority. The local
HTTP command authority token permits the request to attempt the fixed recovery
command. It does not grant permission by itself, and it does not make the
denied request replayable.

## Error Handling

Unavailable local state is a bounded recovery response, not a traceback.
Missing databases, grant-read errors, runtime diagnostic errors, source
diagnostic errors, missing selected provider metadata, inactive callers, and
active grants should return `recovery_state: "not_recovered"` with bounded
reason metadata.

Missing service wiring should return bounded `503` responses. Authorization
failures should return bounded `401` responses.

The route must not expose raw exceptions, tracebacks, locals, raw response
bodies, source paths, authority tokens, request metadata, app home, plugin
source roots, settings values, or secrets.

## Test Plan

Add or update tests in small layers:

1. Architecture guards:
   - ADR-058 exists and is accepted before implementation.
   - HTTP exposes exactly one `POST /api/v1/permission-recovery/system-gate`
     route.
   - No `GET`, `PUT`, `PATCH`, `DELETE`, generic recovery, generic grant,
     prompt lifecycle, retry, replay, idempotency, or Web Shell recovery
     surface exists.
   - Generic permission grant command policy remains CLI-only.
   - HTTP recovery app-service code does not invoke providers, append traces,
     reserve idempotency, create envelopes, append prompt/recovery events,
     create jobs/runs/branes/relations, or import top-level plugins.
   - Any extracted durable grant lifecycle helper is referenced only by the
     generic CLI grant command and the fixed recovery command implementation.

2. App-service tests:
   - before grant: recovery succeeds and creates one active fixed grant;
   - after grant: recovery returns not recovered and does not append events;
   - after revoke: recovery succeeds and reactivates the fixed grant;
   - missing database: not recovered and no home/database initialization;
   - grant-read error: not recovered with diagnostic unavailable semantics;
   - non-HTTP origin: rejected before mutation;
   - no idempotency rows, prompt events, invocation traces, provider calls,
     envelopes, jobs, runs, branes, or relations.

3. HTTP route tests:
   - unauthorized request rejects before app-service execution;
   - authorized promptable state returns recovered;
   - authorized active-grant state returns not recovered;
   - authorized revoked-grant state returns recovered/reactivated;
   - route uses no body-derived or query-derived subject controls;
   - route does not require or consume `Idempotency-Key`;
   - response omits app home, source roots, authority token, request body,
     request headers, command metadata, raw grant rows, and tracebacks.

4. Web Shell guards:
   - no recovery client;
   - no recovery panel;
   - no recovery button/control;
   - no calls to `/api/v1/permission-recovery/system-gate`.

5. Optional dogfood verification:
   - denied fixed local HTTP invocation is promptable;
   - fixed local HTTP recovery succeeds;
   - resubmitted fixed local HTTP invocation succeeds through the normal
     capability invocation command.

## Non-Goals

ADR-058 does not add:

- Web Shell recovery controls;
- browser permission mutation;
- prompt persistence;
- prompt lifecycle events;
- prompt ids;
- recovery ids;
- durable recovery events;
- retry or replay of denied requests;
- provider invocation;
- request envelopes;
- response envelopes;
- idempotency reservation;
- capability invocation traces;
- generic recovery;
- generic local HTTP permission grants;
- caller, capability, provider, risk, payload, actor, prompt, request, or
  source-root controls;
- database migrations;
- new grant lifecycle semantics;
- background workers;
- settings or secrets UI;
- cloud sync;
- marketplace trust; or
- plugin-provided frontend surfaces.

## Audit Notes

The pre-plan boundary audit found three constraints that should be preserved
in ADR-058 implementation:

1. `PERMISSION_GRANT_COMMAND_POLICY` currently admits
   `kernel.permission_grants.grant` only from `local.cli`. Keep that invariant.
2. The HTTP recovery path should not duplicate SQL or grant event composition.
   If shared code is needed, extract a package-internal helper from
   `commands.py` and guard its call sites.
3. Existing architecture guards intentionally forbid HTTP and Web Shell
   recovery. ADR-058 implementation must replace those broad forbiddance
   guards with one precise HTTP recovery allowlist while keeping Web Shell
   recovery forbidden.
