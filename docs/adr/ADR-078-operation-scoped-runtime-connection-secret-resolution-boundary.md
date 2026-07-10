# ADR-078: Operation-Scoped Runtime Connection Secret Resolution Boundary

Date: 2026-07-03

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as a provider-agnostic capability boundary.
ADR-072 accepted provider metadata facets so active provider descriptors stay
small. ADR-073 accepted a typed, text-first `model.infer` invocation contract.
ADR-074 accepted the general connection and secret-vault boundary:

```text
provider or integration plugin
-> source-only connection type declaration
-> host-managed local connection instance
-> host-mediated vault backend
-> approved capability invocation or trusted local command
-> lazy secret resolution for a selected connection
```

ADR-075 added durable local connection metadata and global defaults. ADR-076
added the first vault backends, trusted local secret mutation, metadata-only
secret lifecycle events, and combined connection onboarding. ADR-077 admitted
narrow trusted local HTTP setup mutation routes for future shell onboarding.

The project can now create configured local connections and store required
secrets without persisting raw secret material. The project still has no
runtime plugin secret read, no provider plugin secret access, no official
OpenAI, Anthropic, Gemini, Ollama, Brave Search, Slack, or other provider SDK
behavior, no provider/model scoped grants, no Web Shell onboarding UI, and no
secret read audit events.

That absence is intentional. Local setup and runtime use are different
authority boundaries. A browser or CLI can create a connection only through a
trusted local command. A provider plugin should see secret material only while
servicing an already-approved capability invocation, and only for a usable
connection it is allowed to use.

The current runtime provider handler path is deliberately small:

```text
capability invocation request envelope
-> selected provider handler
-> JSON response envelope
-> capability invocation trace
```

Handlers currently receive only the request envelope. The current vault port
supports mutation and presence checks, but not secret reads. The next boundary
must decide how a selected provider can use a configured connection without
turning the vault into a generic plugin API or smuggling provider SDK setup
into adapter code.

## Problem Statement

The dangerous shortcut is:

```text
provider plugin
-> get_secret("os:some.ref")
-> provider SDK call
```

That shape gives plugins a generic secret-read primitive detached from
connection type declarations, selected connection policy, provider identity,
capability permission, disabled/deleted state, schema drift, and future
cross-plugin grants.

A second dangerous shortcut is:

```text
provider plugin
-> private plugin setting or env var
-> provider SDK call
```

That would bypass the connection lifecycle accepted by ADR-074 through
ADR-077 and would make setup state invisible to the host.

A third dangerous shortcut is:

```text
model.infer provider
-> OpenAI/Anthropic/Gemini adapter
-> decide connection and secret semantics inline
```

That would force the first official provider implementation to become the
hidden owner of runtime connection selection, secret read policy, and error
normalization.

The project needs the missing middle layer:

```text
approved capability invocation
-> operation-scoped provider context
-> usable host-managed connection
-> requirement-name secret resolution
-> provider handler uses ephemeral secret material
```

## Options Considered

### Option A: Operation-Scoped Provider Context

Add a runtime invocation context supplied by the host to context-aware provider
handlers. The context may resolve a usable connection for the selected
provider plugin and read required secrets by connection requirement name.

This is the chosen option. It keeps secret access tied to an approved
operation and a selected provider identity. It also keeps the active provider
descriptor small and avoids exposing a generic vault to plugins.

### Option B: Generic Runtime Vault Read API

Expose a generic API such as:

```text
context.get_secret("os:shared.openai.personal")
```

This is rejected. `SecretRef` is an address, not authority. A generic ref
reader would let plugins think in raw secret refs instead of connection
contracts, selected usable connections, and requirement names.

### Option C: Provider SDK First

Implement the first official provider plugin and let the provider adapter
shape runtime connection access.

This is rejected. It would create visible progress, but it would hide a
platform boundary inside one concrete adapter. The same connection and secret
resolution rules must serve model providers, search providers, Slack, GitHub,
enterprise APIs, local runtimes, and future third-party plugins.

### Option D: Expand Active Provider Descriptors

Add connection type ids, secret requirement names, selected default
connection ids, or vault-read handles to `ActiveCapabilityProviderDescriptor`.

This is rejected. ADR-072 already established that active provider descriptors
remain minimal routing and authority identity. Runtime connection access is an
operation concern, not descriptor metadata.

## Decision

Use Option A.

branespace adopts this boundary:

> Runtime secret access is allowed only through an operation-scoped provider
> context created by the host for an approved capability invocation. Provider
> plugins may resolve usable connections they own and read secrets by
> requirement name. They do not receive a generic vault, arbitrary `SecretRef`
> reader, or durable secret access.

This ADR accepts the ADR-074 Phase 6 provider prerequisite. Phase 5 was the Web
Shell onboarding slice. This ADR does not add provider SDK calls, Web
Shell onboarding UI, HTTP secret read routes, provider/model scoped grants,
durable model invocation events, streaming, cross-plugin connection grants, or
secret read audit events.

## Boundary Rules

### 1. Runtime Secret Access Is Operation-Scoped

Secret values may be resolved for provider runtime code only while servicing an
approved capability invocation.

The operation context is created after:

- command admission succeeds;
- payload validation succeeds;
- capability route selection succeeds;
- permission admission succeeds;
- a provider handler is selected.

The context must not exist during source discovery, activation contract
resolution, runtime import, handler registration, local HTTP setup mutation,
connection inspection, preflight inspection, or promptability diagnostics.

### 2. Provider Context Is A Host Object

The host supplies a context object conceptually shaped like:

```python
def handler(request_envelope, context):
    connection = context.require_default_connection(
        "ai.branespace.provider.openai.connection.account"
    )
    api_key = connection.require_secret("api_key")
```

The exact implementation may use protocols, dataclasses, or adapters, but the
boundary is fixed:

- the provider receives a scoped context;
- the context is created by host/app-service composition;
- the context is tied to the selected invocation and selected provider;
- the context is not persisted;
- the context is not available to source-only plugins.

Existing one-argument handlers remain valid for providers that do not need
runtime host access. Context-aware handlers may opt into the host context
through a separately validated handler shape.

### 3. Connections Are Resolved By Connection Type

The first accepted runtime resolution path is:

```text
global default per connection type
```

The context may expose:

```text
require_default_connection(connection_type_id)
```

The first slice does not accept per-invocation connection ids, connection
selection in arbitrary payload metadata, user-specific defaults, project
defaults, model-specific defaults, or provider-private default logic.

Future connection selection scopes require a separate ADR.

### 4. Provider Plugins May Use Their Own Connection Types First

For the first runtime slice, a selected provider plugin may resolve only
connection types declared by the same plugin id:

```text
selected_provider_plugin_id == connection_type.declaring_plugin_id
```

This allows:

```text
ai.branespace.provider.openai
-> ai.branespace.provider.openai.connection.account
```

It does not yet allow:

```text
third-party dashboard plugin
-> OpenAI account connection
```

Cross-plugin use of shared connection instances remains important, but it
requires a separate explicit grant or policy boundary. Connection type
declarations must not hard-code allowed consumer plugin lists.

### 5. Only Usable Connections Can Resolve Secrets

A runtime connection is usable only when:

- the connection exists;
- the connection status is `active`;
- the connection is not tombstone-deleted;
- the connection type declaration is currently activated;
- the connection declaring plugin matches the activated declaration;
- the recorded connection type digest matches the activated declaration;
- settings still validate against the closed settings schema;
- required secret refs are present;
- no unknown secret requirement names are present;
- the required secret ref resolves to a readable backend value.

Disabled connections remain inspectable and updateable by trusted local
authority, but they must not be usable for runtime secret resolution.

### 6. Secrets Are Read By Requirement Name

Provider code should not request arbitrary secret refs. It should request
declared requirement names from a resolved runtime connection:

```text
connection.require_secret("api_key")
```

The host maps the requirement name to the connection's stored `SecretRef` and
then resolves the value through the namespace backend.

The provider may receive a redacted secret wrapper such as `SecretValue`.
String and repr formatting must remain redacted. Revealing the raw value must
be an explicit operation in provider code.

### 7. Readable Vault Access Is Host-Only

ADR-078 accepts a future readable vault backend contract for host runtime
composition. It does not expose the vault object directly to plugins.

The first readable namespaces should align with ADR-076:

```text
os
env
dotenv
```

Read behavior:

- `os:` reads from OS-native credential storage;
- `env:` reads from process environment variables;
- `dotenv:` reads from one host-configured dotenv file;
- unknown namespaces are unavailable;
- read failures are sanitized;
- raw secret values are never logged, traced, evented, or returned by HTTP.

`env:` and `dotenv:` remain read-only for mutation. Read-only mutation status
does not mean runtime-unreadable.

### 8. Secret Reads Are Not Evented In This Slice

ADR-078 does not append durable read events.

The context may fail with sanitized in-process errors such as:

```text
connection unavailable
secret requirement missing
secret backend unavailable
secret value not found
```

Failures must not include raw secret values, dotenv paths, environment values,
platform credential output, provider request payloads, authority tokens,
stack traces, or local source roots.

Secret read audit, if needed later, requires a separate ADR because it carries
privacy, volume, and observability trade-offs.

### 9. Capability Traces Stay Secret-Free

Existing capability invocation traces may continue to record provider
selection, admission, invocation state, and failure categories. They must not
record secret values, raw refs used for reads, dotenv paths, environment
values, provider SDK request bodies, or backend stderr.

ADR-078 does not add durable model invocation events, provider usage events,
stream events, or raw request/response persistence.

### 10. No New HTTP Or Web Shell Secret Read Surface

ADR-078 does not admit:

```http
GET  /api/v1/secrets/{secret_ref}
POST /api/v1/secrets/read
POST /api/v1/connections/{connection_id}/secrets/read
```

The temporary Web Shell may later configure connections through ADR-077 setup
routes, but it must not read secret material. Provider runtime access remains
behind capability invocation and host context.

### 11. Provider SDK Calls Remain Deferred

The first implementation after this ADR should prove the boundary with a
deterministic local provider. It should not call OpenAI, Anthropic, Gemini,
Ollama, Brave Search, Slack, or any network service.

Official provider SDK calls require later accepted boundaries for:

- provider request and response normalization;
- provider-specific error mapping;
- usage and cost metadata;
- provider/model scoped policy;
- streaming and cancellation;
- durable model invocation facts.

## Conceptual Flow

```text
caller plugin
-> capability invocation request
-> command admission
-> route selected provider
-> permission allowed
-> request envelope created
-> selected provider handler loaded
-> host creates provider invocation context
-> handler requires default connection for its own connection type
-> context resolves usable connection
-> handler requires secret by requirement name
-> context reads secret value ephemerally
-> handler returns JSON response
-> generic response envelope and trace remain secret-free
```

## Implementation Guidance

The future implementation should be narrow:

- add a host-only readable secret port or protocol;
- add read behavior to `os`, `env`, and host-configured `dotenv` adapters;
- add a runtime connection resolver over existing connection projections and
  activated connection type contracts;
- add an operation-scoped provider invocation context;
- allow context-aware provider handlers while preserving one-argument
  handlers;
- test with a deterministic local provider that requires one secret;
- add guards preventing generic plugin vault access and HTTP secret read
  routes.

The implementation should not add new provider SDK dependencies.

## Consequences

Positive:

- real provider plugins can be built without raw secret settings;
- the active provider descriptor remains small;
- connection lifecycle stays host-managed and inspectable;
- provider runtime access is tied to approved capability invocation;
- setup surfaces and runtime use remain separate authority boundaries;
- third-party providers can dogfood the same substrate as first-party
  providers.

Costs:

- official provider implementation waits one more slice;
- provider handlers need a context-aware calling convention;
- readable vault behavior must be carefully tested for redaction;
- cross-plugin shared connection use remains deferred.

## Follow-Up Work

After ADR-078 is accepted, the recommended sequence is:

1. Implement the operation-scoped provider context with a deterministic local
   provider proof.
2. Design provider/model scoped policy and connection-use grants if the first
   real provider needs stronger access semantics.
3. Implement the first official model provider plugin slice, likely OpenAI
   first, then Anthropic and Gemini, with Ollama treated as a local runtime
   provider.
4. Design durable model invocation facts, streaming, cancellation, and usage
   metadata before broad provider expansion.
