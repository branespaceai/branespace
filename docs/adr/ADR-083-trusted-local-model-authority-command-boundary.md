# ADR-083: Trusted Local Model Authority Command Boundary

Date: 2026-07-04

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as a provider-agnostic, policy-gated model
inference capability. ADR-073 accepted the text-first
`model.infer.request.v1` and `model.infer.response.v1` contracts. ADR-074
through ADR-078 added connection, vault, onboarding, and operation-scoped
runtime secret-resolution boundaries. ADR-079 added exact provider/model
scoped authority. ADR-080 added metadata-only durable model invocation facts.
ADR-081 added the first official OpenAI runtime boundary. ADR-082 added the
first trusted local model-specific invocation command.

The project can now execute the intended shape:

```text
branespace model-inference invoke
  --caller-plugin-id <caller>
  --provider-id <provider>
  --model-id <model>
```

That command correctly requires an explicit caller, provider, and model. It
also correctly delegates to the existing scoped authority check before any
real model provider runs.

However, a normal local operator still cannot complete a real provider loop
cleanly. The existing trusted CLI permission command:

```text
branespace permission-grants grant
```

creates only the older unscoped permission shape:

```text
caller_plugin_id + capability_name + risk_class
```

For a declared real model provider such as OpenAI, ADR-079 requires the exact
`model.infer.authority_scope.v1` scoped grant. That scoped grant exists in the
kernel/domain and persistence substrate, but today it is only created through
service/test helpers rather than through a trusted local operator command.

The next unsafe shortcut would be:

```text
real model invocation denied by scoped authority
-> use generic unscoped grant anyway
-> provider execution
```

That would collapse the model/provider authority boundary before the first
real product-grade model invocation path is proven.

## Problem Statement

branespace needs a trusted local way to grant and revoke exact model
authority for one caller, one provider, and one model.

The operation must:

- be model-specific, not a raw generic scoped permission editor;
- require an explicit caller plugin id;
- require an explicit provider id and model id;
- derive provider plugin id, provider class, data-egress class, connection
  type id, and risk class from active runtime/provider contracts;
- create or revoke the exact `model.infer.authority_scope.v1` scoped grant;
- remain CLI-only in the first slice;
- preserve the distinction between permission authority, connection setup,
  secret resolution, and provider execution.

It must not add model defaults, provider defaults, model catalogs, assistant
identity, conversation behavior, HTTP/Web Shell mutation surfaces, raw
authority JSON input, or provider execution during authorization.

## Options Considered

### Option A: Model-Specific Authority Commands

Add model-specific trusted local commands under `model-inference`, such as:

```text
branespace model-inference authority grant
branespace model-inference authority revoke
```

The command accepts caller, provider, and model ids, derives the authority
scope from activated runtime/provider contracts, and calls the existing scoped
grant service.

This is the chosen option. It exposes the operation at the product boundary
the user is trying to authorize while hiding raw scoped-permission mechanics.

### Option B: Generic Raw Scoped Permission Command

Add a command such as:

```text
branespace permission-grants grant-scoped --authority-scope-json ...
```

This is rejected for the first slice. It would be powerful and reusable, but
it would expose raw internal authority JSON before branespace has more than
one accepted scoped authority schema. It would also make users responsible for
provider class, data-egress class, connection provenance, and digest details.

### Option C: Developer-Only Manual Helper

Document a local script or Python snippet that calls `ScopedPermissionGrantService`
directly.

This is rejected. It would unblock a local smoke test, but it would not be a
production-grade onboarding path and would encourage bypassing the permission
surface.

### Option D: Make Generic High-Risk Grants Authorize Real Providers

Treat the existing unscoped `model.infer` high-risk grant as sufficient for
official providers.

This is rejected by ADR-079. It would grant too much authority and would make
provider/model/data-egress scope meaningless.

## Decision

Use Option A.

branespace adopts this boundary:

> Exact model provider authority is granted and revoked through trusted local,
> model-specific commands under `model-inference authority`. The command takes
> explicit caller, provider, and model ids, derives the
> `model.infer.authority_scope.v1` payload from active runtime/provider
> contracts, and persists only the existing scoped permission grant facts. It
> does not accept raw authority JSON, create provider/model defaults, execute a
> provider, create a caller plugin, or expose HTTP/Web Shell authority
> mutation.

This ADR accepts the trusted local model authority command boundary. It does
not add a first-party assistant plugin, conversation/message branes, model
catalogs, provider defaults, model defaults, HTTP/Web Shell model authority
routes, generic scoped permission editing, provider execution, prompt/output
persistence, or connection secret resolution changes.

## Boundary Rules

### 1. Commands Are Model-Specific

The first accepted command namespace is:

```text
branespace model-inference authority
```

The first accepted subcommands are:

```text
grant
revoke
```

The implementation may choose exact parser names consistent with the existing
CLI style, but it must keep the operation under the `model-inference`
surface, not as a raw generic `permission-grants` scoped JSON editor.

### 2. Required Inputs Are Explicit

The commands must require:

```text
--caller-plugin-id
--provider-id
--model-id
```

They may accept:

```text
--actor-id
--plugin-source-root
```

The commands must not accept:

- raw authority scope JSON;
- authority scope digest;
- provider plugin id;
- provider class;
- data-egress class;
- connection type id;
- risk class;
- connection id;
- secret ref;
- prompt text;
- model input payload.

Those values either come from active provider/caller contracts, are unrelated
to permission authority, or belong to invocation-time state.

### 3. Scope Is Derived From Active Runtime Contracts

The command must derive `model.infer.authority_scope.v1` from active runtime
state.

For the selected provider id, there must be an active provider descriptor for:

```text
capability: model.infer
```

and a matching `ModelInferenceProviderAuthorityDescriptor` declaring:

```text
provider_id
provider_plugin_id
provider_class
data_egress_class
connection_type_id
```

The command derives:

```text
risk_class
provider_plugin_id
provider_class
data_egress.class
connection.connection_type_id
```

from the selected active provider and authority descriptor. The user supplies
only the exact selected model id.

If no active model authority descriptor exists for the selected provider, the
command must fail rather than create an unscoped grant or guess authority
metadata.

### 4. Caller Must Be Explicit And Activated

The command must not create a caller plugin, default to a caller, or invent a
synthetic caller identity.

The caller plugin must be active and must declare a requirement on:

```text
model.infer
```

If the caller is missing, inactive, or does not declare the capability, the
command must fail before writing scoped permission state.

This preserves the ADR-082 rule that the first serious model invocation path
uses an explicit real caller plugin.

### 5. Grant And Revoke Use Existing Scoped Permission Facts

Grant must persist through the existing scoped permission grant service using
the exact key:

```text
caller_plugin_id
capability_name: model.infer
risk_class
authority_scope_schema_id: model.infer.authority_scope.v1
authority_scope_digest
```

Revoke must derive the same scope and revoke the matching scoped grant.

Both commands must append only the existing scoped permission lifecycle events.
They must not introduce a parallel model-authority event stream in this slice.

### 6. Connection Setup Remains Separate

The authority scope includes `connection_type_id` for provenance, but the
grant does not create, select, validate, read, update, or delete connection
instances.

Connection creation, default connection selection, and secret storage remain
owned by ADR-074 through ADR-078.

This means an authority grant may exist before a usable default connection is
configured. Invocation still fails later if the provider cannot resolve its
connection or required secret.

### 7. Provider Execution Is Not Part Of Authority Granting

The authority command must not call the provider handler, resolve secrets, or
send a model request.

The only provider-runtime behavior it may inspect is metadata needed to derive
the active authority descriptor. No prompt text, model input blocks, provider
request bodies, provider response bodies, or model outputs are involved.

### 8. CLI-Only First Slice

The first implementation is a trusted local CLI/app-service command only.

This ADR does not add:

- local HTTP model authority mutation routes;
- Web Shell model authority controls;
- browser-origin authority mutation;
- remote API access;
- idempotency registry behavior for this command;
- background workers or scheduled grants.

Any HTTP or Web Shell authority surface requires a later ADR.

### 9. Output Is Metadata-Only

The command output may print a sanitized summary:

```text
caller_plugin_id
capability_name
risk_class
provider_id
provider_plugin_id
provider_class
model_id
data_egress_class
connection_type_id
authority_scope_schema_id
authority_scope_digest
status
already_granted / reactivated
grant_found / already_revoked
```

It must not print:

- secret refs;
- secret values;
- connection ids;
- prompt text;
- model output;
- raw provider JSON;
- raw authority JSON unless a later diagnostic boundary accepts it.

## Real Provider Smoke Path

After implementation, the first real local OpenAI smoke path should be:

```text
activate explicit caller plugin that requires model.infer
activate ai.branespace.provider.openai
create/default an OpenAI connection
grant exact OpenAI model authority
invoke the selected OpenAI model
inspect metadata-only model invocation and trace facts
```

Automated tests should remain deterministic and fake-network. A real OpenAI
smoke run should be manual/local because it requires a user-owned secret,
network access, external data egress, and potential provider cost.

## Consequences

Positive:

- a normal local operator can create the exact authority required by ADR-079;
- the first real provider invocation path no longer needs test-only helpers;
- the command is understandable at the model-inference product boundary;
- scoped permission internals remain hidden behind a capability-specific
  command;
- provider/model/data-egress authority remains exact.

Negative:

- this adds another trusted local command before a full permission UX exists;
- there is still no first-party assistant caller plugin, so a real smoke path
  requires an explicit activated caller plugin;
- the command must load enough active runtime metadata to derive authority,
  so tests must guard that it does not execute providers or resolve secrets.

Neutral:

- generic scoped permission commands may still be useful later after multiple
  scoped authority schemas exist;
- HTTP/Web Shell authority UX remains a separate future boundary;
- provider/model defaults remain intentionally absent.

## Implementation Boundary

The next implementation plan should:

- add a transport-neutral model authority app-service command;
- add `model-inference authority grant`;
- add `model-inference authority revoke`;
- derive authority from active provider descriptors and
  `ModelInferenceProviderAuthorityDescriptor`;
- require an active caller that declares `model.infer`;
- use `ScopedPermissionGrantService` for persistence;
- print sanitized metadata-only summaries;
- add deterministic CLI and service tests;
- add architecture guards that no raw scoped authority JSON command,
  HTTP/Web Shell authority route, model/provider defaults, assistant caller,
  provider execution, secret resolution, or prompt/output persistence is added.

The next implementation plan should not:

- create a first-party assistant plugin;
- add default callers, providers, models, or aliases;
- add generic scoped grant JSON editing;
- add provider execution to authority commands;
- add connection or secret lifecycle changes;
- add HTTP/Web Shell authority mutation;
- persist prompt or output content.

## Companion Documents

- `docs/superpowers/specs/2026-07-04-trusted-local-model-authority-command-boundary-design.md`
