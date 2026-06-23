# First Local Capability Provider Invocation Design

Date: 2026-06-23

## Status

Draft

## ADR

ADR-034: First Local Capability Provider Invocation

## Problem

ADR-033 defined the host-owned request and success response envelopes needed
before provider execution. The system can now prepare a request envelope only
when command admission, payload validation, routing, selected-provider
permission admission, and handler-aware preflight all pass.

The next slice should prove the complete local plugin/capability chain by
calling a validated process-local provider handler. This must be narrow. The
first invocation path should not become durable execution, HTTP mutation,
provider-specific schema validation, async policy, or a real external provider
integration.

## Recommended Option

Use Option B from ADR-034: local CLI-only synchronous invocation.

Add a transport-neutral app-service invocation boundary that:

- prepares the ADR-033 request envelope;
- finds the selected validated provider handler in the process-local runtime
  snapshot;
- calls the handler synchronously with the request envelope;
- validates the provider return value as a JSON object;
- wraps success in the ADR-033 response envelope;
- maps bounded failure states without durable writes.

Expose this through a trusted local CLI command only.

## Goals

- Prove the repo-local system caller/provider probe can invoke through the
  normal plugin, capability, permission, preflight, envelope, and handler
  chain.
- Keep command origin trusted and fixed by CLI composition as `local.cli`.
- Keep provider handler callables process-local and out of all DTOs, CLI
  output, HTTP contracts, event payloads, SQL rows, and logs.
- Validate provider return values with the existing generic JSON-object
  envelope rules.
- Map provider failures and invalid returns into diagnostic app-service
  results.
- Preserve HTTP read-only constraints.
- Avoid durable state and runtime overreach.

## Non-Goals

- HTTP invocation or mutation.
- Durable invocation records or events.
- Jobs, runs, moves, workers, retries, leases, cancellation, or idempotency.
- Async handlers, streaming, generators, or partial output.
- Provider-specific request or response schemas.
- Failed response envelopes as kernel contracts.
- Real external model, tool, channel, device, or robotics providers.
- Plugin runtime command APIs.
- Permission grant mutation.
- Plugin lifecycle mutation.
- Settings validators or writes.
- Migrations.
- Frontend or shell UI.
- Marketplace trust, signing, sandboxing, or provenance.

## Design

### Invocation State Model

The app-service invocation result should use these states:

- `command_denied`
- `payload_invalid`
- `unavailable`
- `not_routed`
- `admission_denied`
- `handler_missing`
- `provider_failed`
- `response_invalid`
- `succeeded`

Ordering:

```text
command denied
-> command_denied

command allowed + payload invalid
-> payload_invalid

command allowed + payload valid + envelope preparation unavailable
-> unavailable

command allowed + payload valid + envelope preparation not_routed
-> not_routed

command allowed + payload valid + envelope preparation admission_denied
-> admission_denied

command allowed + payload valid + envelope preparation handler_missing
-> handler_missing

command allowed + payload valid + envelope ready + selected handler missing
-> handler_missing

command allowed + payload valid + envelope ready + selected handler raises
-> provider_failed

command allowed + payload valid + envelope ready + selected handler returns
invalid data
-> response_invalid

command allowed + payload valid + envelope ready + selected handler returns a
JSON object
-> succeeded
```

The second handler-missing check protects against stale or inconsistent
process-local diagnostics. Invocation must not assume that an earlier ready
diagnostic is itself a callable.

### Handler Signature

The first supported handler signature should be:

```python
handler(request_envelope)
```

where `request_envelope` is `CapabilityInvocationRequestEnvelope`.

No keyword injection, alternate signatures, async handlers, or typed provider
payload objects are supported in this slice.

### Response Validation

Providers return only the response data object, not host metadata.

The host creates:

```python
CapabilityInvocationResponseEnvelope(
    invocation_id=request_envelope.invocation_id,
    provider_id=request_envelope.selected_provider_id,
    provider_plugin_id=request_envelope.selected_provider_plugin_id,
    capability_name=request_envelope.selected_capability_name,
    data=provider_return_value,
)
```

The same JSON-object rules used by ADR-033 apply to response data. Invalid
provider returns produce `response_invalid`, not an uncaught exception.

### App-Service Boundary

Create a transport-neutral app service under `branespace/app/services`, likely
`capability_invocations`.

The service may compose:

- ADR-033 envelope preparation;
- plugin runtime loading;
- process-local provider handler lookup;
- response envelope validation.

It must not import HTTP surfaces, CLI modules, top-level `plugins/`, SQL
mutation paths, event appenders, permission grant commands, plugin lifecycle
commands, or runtime job/run/move mutation services.

The kernel should not gain concrete invocation behavior. Existing envelope
contracts can remain the kernel-owned abstract boundary.

### Handler Lookup

Handler lookup should match the selected provider id in the prepared request
envelope against validated `ProviderHandlerReference` values from the runtime
loading result.

Only the selected provider's validated handler may be called. If there is no
matching handler reference, return `handler_missing`.

If avoiding duplicate runtime loading requires helper extraction, keep that
helper inside app-service composition and return sanitized diagnostics plus
process-local handler references only to invocation internals.

### CLI

Add:

```bash
branespace capability-invocations invoke \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --payload-json '{}' \
  --plugin-source-root plugins
```

Optional provider id:

```bash
branespace capability-invocations invoke \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --payload-json '{}' \
  --plugin-source-root plugins
```

Do not add `--command-origin`. The CLI composition supplies
`LOCAL_CLI_COMMAND_ORIGIN`.

The CLI output should be deterministic and script-inspectable. It may show:

- invocation state and reason;
- command metadata;
- selected provider metadata;
- response data on success;
- bounded provider failure or response validation diagnostics.

It must not show handler reprs, module names, function names, tracebacks,
locals, or plugin runtime object reprs.

### Failure Diagnostics

Provider exceptions should map to `provider_failed`. The diagnostic may include
the exception type name and a generic failure reason. It must not include:

- provider exception messages;
- traceback text;
- local variables;
- handler reprs;
- source paths;
- secrets.

Invalid provider returns should map to `response_invalid` with the envelope
validation message.

## Test Plan

Add focused tests for:

- ready system probe invocation succeeding end to end;
- handler receiving `CapabilityInvocationRequestEnvelope`;
- handler receiving host-owned selected provider metadata;
- handler receiving immutable payload copied from caller input;
- response envelope copying metadata from the request envelope, not provider
  return data;
- command denial short-circuiting before payload validation, home resolution,
  runtime loading, grants, routing, permission, or handler diagnostics;
- invalid JSON CLI payload failing before runtime loading;
- non-object JSON payload failing before runtime loading;
- `unavailable`, `not_routed`, `admission_denied`, and `handler_missing`
  states not invoking handlers;
- selected handler missing at call time returning `handler_missing`;
- provider exceptions returning `provider_failed` without exception-message,
  traceback, or handler leakage;
- non-object or non-JSON provider returns returning `response_invalid`;
- successful response data being frozen or copied against later mutation;
- invocation not appending events, creating durable records, mutating grants,
  mutating plugin lifecycle, delivering lifecycle signals, or recording
  runtime observations;
- CLI rejecting `--command-origin`;
- HTTP exposing no invocation route;
- architecture guards preserving app-service, kernel, HTTP, data-layer,
  plugin, and callable-leakage boundaries.

## Verification

Targeted verification should include new invocation tests plus existing
envelope, preflight, CLI, and architecture tests:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocations \
  tests.test_capability_invocation_envelopes \
  tests.test_capability_invocation_preflight \
  tests.test_cli \
  tests.test_architecture
```

Full verification:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

## Implementation Notes

- Prefer reusing ADR-033 envelope preparation rather than duplicating command,
  payload, routing, and permission logic.
- Keep public DTOs callable-free. If process-local handler references are
  needed, confine them to app-service internals.
- Treat the first invocation id as process-local correlation only.
- Keep provider failure diagnostics bounded and non-secret-bearing.
- Do not add durable records as a side effect of making invocation visible.
