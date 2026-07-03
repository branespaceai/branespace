# Operation-Scoped Runtime Connection Secret Resolution Boundary Design

Date: 2026-07-03

## Status

Draft for review. Companion to proposed ADR-078.

## Target ADR

ADR-078: Operation-Scoped Runtime Connection Secret Resolution Boundary

## Goal

Define ADR-074 Phase 5:

```text
operation-scoped provider context
runtime usable connection resolution
runtime secret reads by requirement name
without generic plugin vault access
without HTTP or Web Shell secret read routes
without provider SDK behavior
```

The design answers one question:

```text
How can branespace let a selected provider plugin use a configured local
connection during an approved capability invocation without turning secret
refs or vault backends into generic plugin authority?
```

The answer is:

```text
approved capability invocation
-> host-created provider invocation context
-> provider-owned default connection by connection type
-> requirement-name secret read
-> ephemeral SecretValue
-> secret-free response envelope and trace
```

## Current State

The repository currently has:

- source-only connection type declarations;
- first-party inert connection type examples for OpenAI, Anthropic, Gemini,
  Ollama, Brave Search, and Slack;
- activated connection type contract resolution;
- stable connection type digests;
- durable local connection metadata and lifecycle events;
- global default per connection type;
- trusted CLI and trusted local HTTP setup mutation paths;
- metadata-only secret lifecycle events;
- vault mutation and presence checks for `os`, `env`, and `dotenv`;
- read-only `env:` and host-configured `dotenv:` mutation fallback behavior;
- generic capability invocation routing, permission admission, handler
  invocation, response envelope wrapping, and traces;
- deterministic local model inference proof;
- guards against runtime `context.get_secret`.

The repository does not have:

- runtime secret reads;
- provider plugin access to secret values;
- context-aware provider handler calls;
- official provider SDK calls;
- provider/model scoped grants;
- cross-plugin connection-use grants;
- secret read events;
- durable model invocation events;
- Web Shell onboarding UI;
- HTTP secret read routes.

## Design Recommendation

Add an operation-scoped provider context as the runtime access boundary.

The future implementation should let selected provider handlers opt into a
second host-supplied argument:

```python
def handler(request_envelope, context):
    connection = context.require_default_connection(
        "ai.branespace.provider.openai.connection.account"
    )
    api_key = connection.require_secret("api_key")
    return {"ok": True}
```

This context is not a generic service locator. It is a narrow object tied to:

- the current invocation;
- the selected provider id;
- the selected provider plugin id;
- the selected capability name;
- the approved permission decision;
- the current app home;
- the host-configured vault registry.

Provider code should ask for a connection type it owns and then ask that
connection for a declared secret requirement. It should not ask for raw
`SecretRef` values.

## Scope

In scope:

- host-created operation-scoped provider invocation context;
- context-aware provider handler shape;
- backward-compatible one-argument provider handlers;
- global-default connection resolution by connection type;
- declaring-plugin ownership check for first slice;
- usable connection validation;
- runtime secret reads by requirement name;
- host-only readable vault backend protocol;
- readable `os:`, `env:`, and `dotenv:` behavior;
- sanitized runtime connection and secret errors;
- deterministic local provider proof;
- architecture guards against generic plugin vault access and HTTP secret
  read routes.

Out of scope:

- direct plugin `get_secret("namespace:name")`;
- exposing vault registry objects to plugins;
- arbitrary selected connection ids in invocation payloads;
- per-user, per-project, per-model, or provider-private defaults;
- cross-plugin connection-use grants;
- provider/model scoped permission grants;
- OpenAI, Anthropic, Gemini, Ollama, Brave Search, Slack, or other provider
  SDK calls;
- streaming;
- cancellation;
- durable model invocation events;
- secret read audit events;
- Web Shell setup UI;
- HTTP secret read routes;
- provider request/response normalization.

## Runtime Context Contract

The provider invocation context should expose a small, intention-revealing
surface:

```text
require_default_connection(connection_type_id) -> RuntimeConnection
```

The runtime connection should expose:

```text
connection_id
connection_type_id
declaring_plugin_id
settings
require_secret(requirement_name) -> SecretValue
```

The runtime connection should not expose a generic vault. It also should not
require providers to manipulate `SecretRef` addresses directly.

`SecretValue` should preserve the existing redaction discipline:

```text
str(secret)  -> <secret>
repr(secret) -> SecretValue(<redacted>)
```

The raw value should be revealed only by an explicit method call inside
provider code.

## Connection Resolution Rules

The first accepted runtime resolution path is:

```text
global default per connection type
```

Resolution succeeds only if:

- the selected provider plugin id matches the connection type declaring plugin
  id;
- the connection type declaration is currently activated;
- exactly one activated declaration exists for the requested connection type;
- a global default exists for that connection type;
- the default connection exists;
- the connection is `active`;
- the connection is not deleted;
- the connection declaring plugin id matches the activated declaration;
- the connection type digest matches the activated declaration;
- settings validate against the current closed settings schema;
- required secret refs are present;
- no unknown secret requirement refs are present.

Resolution fails with sanitized errors. It must not leak local paths, raw
secret refs beyond existing non-secret diagnostics, dotenv paths, environment
values, stack traces, or provider SDK details.

## Secret Resolution Rules

Providers resolve secrets by requirement name:

```text
connection.require_secret("api_key")
```

The host maps the requirement name to the connection's stored secret ref.
Then the host reads the secret through the configured namespace backend.

The first readable namespaces are:

```text
os
env
dotenv
```

Expected behavior:

- `os:` reads from OS-native credential storage;
- `env:` reads from process environment variables;
- `dotenv:` reads from one host-configured dotenv file;
- unknown namespaces are unavailable;
- missing values raise sanitized not-found errors;
- read-only mutation namespaces may still be readable at runtime;
- raw secret values are never persisted or returned through diagnostics.

## Handler Invocation

Existing one-argument provider handlers remain valid:

```python
def handler(request_envelope):
    return {"ok": True}
```

Context-aware handlers should be validated explicitly:

```python
def handler(request_envelope, context):
    return {"ok": True}
```

The host should call handlers according to their validated shape, not by
guessing after a failed call. Invalid handler shapes should fail runtime
provider validation or produce a bounded invocation-time error.

## Error Handling

Runtime context errors should be sanitized and stable:

```text
connection unavailable
connection type not owned by selected provider plugin
default connection missing
default connection unavailable
connection contract drift
secret requirement missing
secret value not found
secret backend unavailable
```

Errors must not include:

- raw secret values;
- secret-value lengths;
- deterministic hashes of secret values;
- dotenv file paths;
- environment values;
- OS credential backend output;
- provider request bodies;
- provider response bodies;
- authorization headers;
- idempotency keys;
- tracebacks;
- plugin module names beyond existing runtime diagnostics;
- local source roots.

## Data Flow

```text
caller plugin
-> generic capability invocation
-> command admission
-> route selection
-> permission broker
-> request envelope
-> load selected provider handler
-> create provider invocation context
-> provider handler resolves default connection
-> provider handler resolves secret by requirement name
-> provider handler uses ephemeral SecretValue
-> provider handler returns JSON data
-> generic response envelope
-> secret-free capability trace
```

## Testing Strategy

The later implementation plan should prove:

- one-argument handlers continue to work;
- context-aware handlers receive a context;
- context is available only during invocation, not registration;
- a selected provider can resolve its own default connection;
- disabled, deleted, missing, schema-drifted, and secret-missing connections
  fail closed;
- a provider cannot resolve another plugin's connection type;
- unknown vault namespaces fail closed;
- `env:` and `dotenv:` reads work without allowing mutation;
- raw secret values never appear in events, traces, idempotency rows, HTTP
  responses, logs, or exception messages;
- no HTTP secret read route exists;
- no provider SDK dependencies are added.

## Recommended Next Step

If this design is approved, write the implementation plan for ADR-078 before
touching runtime code.
