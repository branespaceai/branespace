# Trusted Local Model Authority Command Boundary Design

Date: 2026-07-04

## Status

Accepted. Companion to ADR-083.

## Target ADR

ADR-083: Trusted Local Model Authority Command Boundary

## Goal

Define the smallest trusted local command surface for granting and revoking
exact model provider authority.

The design answers one question:

```text
How does a local operator authorize an explicit caller plugin to invoke one
selected model through one selected model provider without exposing raw scoped
permission internals?
```

The answer is:

```text
explicit caller plugin id
-> model-inference authority command
-> active caller/capability contract check
-> active provider runtime authority descriptor
-> derived model.infer.authority_scope.v1
-> existing scoped permission grant service
-> metadata-only scoped permission lifecycle event
```

## Current State

The repository currently has:

- `model.infer` accepted as a high-risk provider-agnostic capability;
- `model.infer.authority_scope.v1` accepted as the first exact scoped
  authority schema;
- generic scoped permission grant domain and persistence services;
- active runtime model provider authority descriptors;
- the official OpenAI provider runtime;
- the trusted local `model-inference invoke` command.

The repository does not have:

- a trusted local command for granting scoped model authority;
- a trusted local command for revoking scoped model authority;
- a generic raw scoped permission CLI;
- a first-party assistant caller plugin;
- HTTP/Web Shell model authority mutation;
- model or provider defaults.

## Recommended Design

Add a narrow model-specific authority command namespace:

```text
branespace model-inference authority
```

with two subcommands:

```text
grant
revoke
```

The command should require explicit caller, provider, and model ids. It should
derive all authority metadata from active runtime/provider contracts and then
call the existing scoped permission grant service.

The design intentionally keeps scoped grant internals out of the command line.
Users should authorize model inference in model terms:

```text
caller X may use provider Y for model Z
```

not by constructing raw authority JSON.

## Alternatives Considered

### Option A: Model-Specific Authority Commands

Recommended. This keeps the first authority command aligned with the product
surface and the accepted model capability contract.

### Option B: Generic Raw Scoped Permission Command

Rejected for this slice. Raw scoped JSON is too low-level and would make users
responsible for provider class, data-egress class, connection provenance, and
authority digest details.

### Option C: Developer-Only Helper

Rejected. It would unblock local smoke testing but would not be a serious
local onboarding path.

### Option D: Unscoped Grants Authorize Real Model Providers

Rejected by ADR-079. A generic high-risk `model.infer` grant is too broad for
real provider/model/data-egress authority.

## Command Shape

Accepted first command shape:

```text
branespace model-inference authority grant
  --caller-plugin-id <plugin-id>
  --provider-id <provider-id>
  --model-id <model-id>
  [--actor-id <actor-id>]
  [--plugin-source-root <path> ...]

branespace model-inference authority revoke
  --caller-plugin-id <plugin-id>
  --provider-id <provider-id>
  --model-id <model-id>
  [--actor-id <actor-id>]
  [--plugin-source-root <path> ...]
```

The command must not accept:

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

## App-Service Boundary

Add a transport-neutral app-service operation under the existing model
inference service area.

The operation should:

1. resolve the local home and database;
2. load active runtime providers using supplied plugin source roots;
3. confirm the caller plugin is active;
4. confirm the caller declares a requirement on `model.infer`;
5. find the selected active provider descriptor for `model.infer`;
6. find the matching `ModelInferenceProviderAuthorityDescriptor`;
7. derive `ModelInferenceAuthorityScope.from_parts(...)`;
8. call `ScopedPermissionGrantService.grant(...)` or `.revoke(...)`;
9. return a sanitized DTO for CLI printing.

It should not:

- call `invoke_model_inference_with_trace`;
- build `model.infer.request.v1`;
- call provider handlers;
- resolve operation-scoped provider context;
- resolve or read secrets;
- inspect connection instances;
- write generic permission grants.

## Derivation Rules

The user supplies:

```text
caller_plugin_id
provider_id
model_id
actor_id, optional
```

The service derives:

```text
capability_name = model.infer
risk_class = selected active provider risk class
provider_plugin_id = selected active provider plugin id
provider_class = selected model authority descriptor provider class
data_egress_class = selected model authority descriptor data-egress class
connection_type_id = selected model authority descriptor connection type id
authority_scope_schema_id = model.infer.authority_scope.v1
authority_scope_digest = digest(scope)
```

If any derived value is unavailable, the command fails without writing scoped
permission state.

## Caller Contract

The caller plugin must be active and must declare that it requires:

```text
model.infer
```

The command must not create, activate, or assume a caller plugin. It must not
default to a host, CLI, system, or assistant caller.

This keeps the first real model invocation loop honest: a caller plugin
requests the capability, a provider plugin provides it, and the authority
grant binds those active contracts.

## Provider Contract

The provider must be active for:

```text
capability: model.infer
```

and must publish a matching model authority descriptor.

For OpenAI this means deriving:

```text
provider_id: ai.branespace.provider.openai.default
provider_plugin_id: ai.branespace.provider.openai
provider_class: cloud_api
data_egress.class: external_provider
connection.connection_type_id: ai.branespace.provider.openai.connection.account
```

The command does not validate provider credentials. It only records authority.

## Connection And Secret Boundary

Connection setup remains separate:

```text
connection create/onboard/default-set
```

Authority grant remains separate:

```text
model-inference authority grant
```

Invocation remains separate:

```text
model-inference invoke
```

The authority command must not read or print secret refs or secret values. It
must not require a default connection to exist. Invocation will later fail if
the selected provider cannot resolve a usable default connection or required
secret.

## Output Boundary

Grant output should include only sanitized authority metadata:

```text
Model authority grant: active
caller_plugin_id: ...
capability_name: model.infer
risk_class: high
provider_id: ...
provider_plugin_id: ...
provider_class: ...
model_id: ...
data_egress_class: ...
connection_type_id: ...
authority_scope_schema_id: model.infer.authority_scope.v1
authority_scope_digest: sha256:...
already_granted: yes/no
reactivated: yes/no
```

Revoke output should include:

```text
Model authority revoke: revoked
caller_plugin_id: ...
capability_name: model.infer
risk_class: high
provider_id: ...
model_id: ...
authority_scope_schema_id: model.infer.authority_scope.v1
authority_scope_digest: sha256:...
grant_found: yes/no
already_revoked: yes/no
```

The output must not include:

- raw authority JSON;
- connection ids;
- secret refs;
- secret values;
- prompt text;
- model output;
- provider request or response data.

## Error Handling

The command should fail with non-zero exit and a sanitized reason when:

- the home is not initialized;
- the caller is inactive;
- the caller does not require `model.infer`;
- the provider is inactive;
- the provider does not provide `model.infer`;
- the provider does not publish model authority metadata;
- the model id is empty or padded;
- scoped grant persistence fails.

The command must not fall back to an unscoped grant on any of these errors.

## Real OpenAI Smoke Path

After implementation, the local real-provider smoke path should be possible
without test-only service helpers:

```text
branespace init
branespace plugins install/enable/activate <explicit caller plugin>
branespace plugins install/enable/activate ai.branespace.provider.openai
branespace connections onboard ... OpenAI api_key ...
branespace connections default-set ...
branespace model-inference authority grant \
  --caller-plugin-id <explicit caller plugin> \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <selected OpenAI model>
branespace model-inference invoke \
  --caller-plugin-id <explicit caller plugin> \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <selected OpenAI model> \
  --input-text "..."
```

This smoke path should remain manual/local. It requires a user-owned OpenAI
secret, network access, external data egress, and possible provider cost.
Automated tests should use deterministic fake provider/runtime fixtures.

## Test Strategy

Unit and integration tests should cover:

- grant derives the exact authority scope from an active provider descriptor;
- grant requires an active caller that declares `model.infer`;
- grant refuses inactive or non-authority providers;
- grant is idempotent and reports `already_granted`;
- grant reactivates a revoked scoped grant and reports `reactivated`;
- revoke derives the same scope and revokes the grant;
- revoke is idempotent for missing or already revoked grants;
- no provider handler is called by grant or revoke;
- no secret vault read occurs during grant or revoke;
- the resulting grant authorizes `model-inference invoke` for the same
  provider/model and not for another model;
- CLI output is sanitized.

Architecture guards should assert that the slice adds no:

- raw `grant-scoped --authority-scope-json` command;
- HTTP/Web Shell scoped model authority mutation route;
- provider/model defaults or aliases;
- assistant caller plugin;
- prompt/output persistence;
- provider execution inside authority commands;
- secret resolution inside authority commands.

## Non-Goals

This design does not add:

- first-party assistant or conversation caller plugin;
- generic scoped permission editor;
- model catalog;
- provider or model defaults;
- model families or wildcard authority;
- budget policy;
- expiration policy;
- connection instance binding;
- HTTP/Web Shell authority UX;
- provider execution;
- prompt or output persistence.

## Next Step

After this spec is reviewed, write an implementation plan for ADR-083. The
implementation should be TDD-first and use Subagent-Driven execution.
