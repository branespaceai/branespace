# ADR-139: Closed Provider Failure Signal And Diagnostic Projection Boundary

Date: 2026-08-24

## Status

Accepted

Accepted on 2026-08-24 after real OpenAI Agent Session failures proved that the
existing coarse provider-failure collapse cannot support an actionable local
operator diagnosis, while raw provider errors would violate the secret and
plugin boundaries.

Amends: ADR-004, ADR-034, ADR-079, ADR-081, ADR-134

Builds on ADR-074, ADR-116, and ADR-118.

## Context

The generic capability membrane correctly collapses arbitrary provider
exceptions to one fixed failure. Model invocation facts then collapse that
failure again to `model_provider_failed`, and a durable Agent Session can show
only a generic bound-model failure. This is safe, but it cannot distinguish a
rejected credential from denied provider access, an unavailable selected
model, account capacity, provider outage, timeout, or local transport failure.

Passing an exception message, HTTP body, provider error object, status text,
header, SDK type, or provider-authored free-form code through Core would expose
secrets or user content and make shared consumers depend on one provider
protocol. Teaching Core OpenAI, Ollama, or another provider's status and error
rules would instead move concrete adapter policy into the host.

The admission gate is met. OpenAI and Ollama are concrete providers of the
same host contract, and the durable Agent Session and CLI are concrete
consumers of model failure facts. A public plugin-author runtime identity,
capability-handler outcome, durable model metadata, and session projection are
long-lived cross-boundary choices. Keeping one coarse failure, passing raw
diagnostics, host-owned protocol classification, and a closed
provider-independent signal have materially different security and ownership
tradeoffs. ADR-081 explicitly deferred error taxonomies to a separate
contract, so this change is not an in-place clarification.

## Decision

Branespace admits one closed provider-independent runtime signal:

```text
signal identity    capability.provider_failure.v1
facade leaf        branespace.plugin_api.runtime.provider_failure_v1
value              CapabilityProviderFailure
code enum          CapabilityProviderFailureCode
```

`CapabilityProviderFailure` is a host-defined immutable value containing
exactly one `CapabilityProviderFailureCode`. It is an alternate provider
handler outcome, not a success response, exception, event, authority object,
retry token, or provider-health declaration. A successful handler still
returns the capability's validated JSON response shape.

The closed v1 codes are:

```text
authentication_failed
access_denied
request_rejected
resource_unavailable
rate_or_quota_limited
provider_unavailable
timeout
transport_failed
provider_failed
```

The host recognizes only the exact canonical value type and one exact enum
member. A subclass, duck-typed object, mapping, arbitrary string, unknown code,
or malformed value is not the signal. Provider exceptions remain governed by
ADR-118: their type, text, cause, context, traceback, locals, and attributes are
ignored and collapse to `provider_failed`. An exception cannot acquire signal
semantics by containing a recognized code.

### Provider-Private Classification

The selected provider adapter owns translation from its private protocol to a
closed code. It may inspect only bounded protocol data already admitted to its
operation and must discard private diagnostics before returning. Numeric HTTP
status, a local timeout, and a local transport outcome are examples of
provider-private classification inputs; they do not become Core fields or
shared mapping policy.

The signal never contains or exposes:

- provider response bodies or arbitrary provider codes;
- prompts, model output, attachment bytes, or echoed request content;
- headers, cookies, API keys, secret refs, connection values, or URLs;
- HTTP status, SDK objects, exception text, file paths, or backend stderr;
- provider request ids, account ids, billing details, or retry delays; or
- free-form detail, user-facing copy, retryability, or fallback advice.

Provider adapters may be more conservative than the taxonomy. When a private
outcome cannot be mapped honestly, they return `provider_failed`. They must not
guess from response text or expose a private classification merely because it
looks non-secret.

### Capability And Model Semantics

The generic capability invocation state remains `provider_failed`. The
recognized code is copied into a separately typed application result field and
then into the existing bounded `provider_error_reason` position of an eligible
generic invocation trace. `provider_error_type` remains the fixed host-owned
category. No provider value can forge invocation, provider, plugin,
capability, risk, authority, or handler identity.

A failed `model.infer` invocation remains:

```text
terminal_state       failed
terminal_reason      model_provider_failed
provider_error_type  provider_error
provider_error_reason <one capability.provider_failure.v1 code>
```

The code does not change request or response schemas, exact model authority,
egress classification, connection provenance, started-event ordering, or the
absence of persisted request and response content. `response_invalid` remains
a different host-owned state and carries no provider-failure code.

When both a generic capability trace and model terminal fact exist for one
invocation, their normalized provider-failure code must agree. Strict Agent
Run child-fact inspection rejects an unknown or contradictory code; it does
not reinterpret the mismatch as a successful or retryable child.

Previously accepted records remain readable. The legacy fixed generic reason
`provider handler raised an exception.` and model reason
`model_provider_failed` normalize to `provider_failed` in new diagnostic
projections. New writes use only the closed v1 codes. Core does not rewrite
event history.

### Durable Session Projection

A failed durable Agent Session turn may expose an optional
`provider_failure_code` only when Core derives it from the exact validated
model-terminal fact linked through that turn's Agent Run provenance. The
session remains `failed`, its outer Agent Run closure remains unchanged, and
the projection does not create a second failure event or mutable diagnosis.

The Shell and HTTP surface may map the code to bounded local copy. They must
not infer a code from exception text, toast text, timing, provider name, model
name, activity frames, browser state, or an HTTP response body. A missing,
legacy, malformed, foreign, or unlinked child fact yields only the conservative
generic diagnosis.

### No Automatic Recovery Semantics

A provider-failure code is a bounded diagnostic claim made by the selected
adapter about one attempt. It does not prove remote account state, model
existence, billing state, whether cost was incurred, or whether an external
effect occurred. No code grants permission, changes routing, disables a
provider, selects fallback, authorizes reconnection, or makes replay safe.

Branespace performs no automatic retry or provider substitution from this
signal. Any later retry, backoff, fallback, circuit-breaker, health, or recovery
contract requires its own authority and uncertain-effect analysis.

## Alternatives Considered

- **Keep one coarse provider failure.** Rejected because the current real
  Shell and CLI consumers cannot distinguish common operator actions.
- **Pass raw provider or exception diagnostics.** Rejected because they may
  contain secrets or user content and couple durable facts to private APIs.
- **Let Core classify provider HTTP and SDK failures.** Rejected because
  provider protocol translation is plugin-owned under ADR-081.
- **Allow free-form provider codes or messages.** Rejected because bounded
  length is not bounded meaning and would create an unreviewed public
  taxonomy.
- **Use a privileged typed exception.** Rejected because an exact immutable
  failure value preserves ADR-118's unconditional arbitrary-exception
  collapse and avoids an exception side channel.
- **Add retryability to each code.** Rejected because diagnostic class does not
  establish idempotency, effect custody, or safe recovery.

## Consequences

Providers can preserve one actionable, secret-safe diagnostic class through
the generic capability membrane, metadata-only model facts, strict Agent Run
provenance, and durable session projections. Core remains provider-independent,
and arbitrary failures stay collapsed.

The taxonomy is deliberately coarse. It cannot reproduce provider dashboards
or explain every remote failure, and it grants no automatic remediation. A new
public facade leaf and closed value must be maintained compatibly, while
provider-private mappings remain independently testable adapter behavior.
