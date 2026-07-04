# ADR-084: Local Model Caller Plugin Boundary

Date: 2026-07-04

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as the provider-agnostic model inference
capability. ADR-073 accepted the first text-only request and response
contracts. ADR-079 accepted exact provider/model scoped authority. ADR-080
accepted metadata-only durable model invocation facts. ADR-081 accepted the
first official OpenAI runtime boundary. ADR-082 added the trusted local
model-specific invocation command. ADR-083 added trusted local model authority
grant and revoke commands.

The intended local model path now has the correct shape:

```text
activated caller plugin requiring model.infer
-> activated OpenAI provider plugin
-> configured OpenAI connection/default
-> exact model authority grant
-> model-inference invoke
-> metadata-only invocation facts and traces
```

One piece is still missing: a serious first-party caller plugin identity for
local model invocation.

Today, tests use fixture caller plugins and the source catalog includes probe
callers for earlier permission and capability work. Those are useful for
diagnostics, but they are not the right caller identity for the first real
OpenAI smoke path. The next unsafe shortcut would be to use:

```text
CLI or host process
-> hidden synthetic caller id
-> model provider invocation
```

or to add an empty runtime module merely so an activated declarative caller
can appear in the active capability registry. Both shortcuts would hide an
architectural mismatch instead of proving the plugin/capability boundary.

## Problem Statement

branespace needs a first-party local model caller plugin that can be installed,
enabled, activated, authorized, and used as the explicit caller for the trusted
local model invocation path.

The caller must be real enough to exercise the plugin and capability system:

- it has a stable plugin id;
- it appears in the repo-local source catalog;
- it declares that it requires `model.infer`;
- it participates in normal plugin lifecycle activation;
- it can receive exact provider/model scoped authority through ADR-083;
- it can be supplied explicitly to `model-inference invoke`.

It must not become a hidden assistant, chat runtime, default caller, model
router, provider selector, prompt store, conversation object, Web Shell
feature, or generic host authority.

The implementation should also correct one app-service composition detail:
activated declarative caller plugins should contribute their manifest-declared
requirements to the active capability registry even when they have no runtime
entrypoint. Provider descriptors, provider handlers, model authority
descriptors, and lifecycle hooks must remain runtime-derived.

This is not a kernel change. The kernel already has an abstract
`ActivePluginDescriptor` with required capabilities. The missing behavior is
in app-service runtime composition.

## Options Considered

### Option A: Source-Only Local Model Caller Plus Activated Requirements

Add a source-catalog plugin:

```text
id: ai.branespace.core.local_model_caller
```

The manifest declares:

```text
requires: [model.infer]
provides: []
entrypoints: {}
```

The app-service runtime loading path treats activated plugin manifests as
active caller declarations for capability requirements, even when there is no
Python runtime entrypoint. Runtime-provided behavior remains runtime-only.

This is the chosen option. It keeps caller identity declarative and avoids a
fake runtime entrypoint.

### Option B: No-Op Runtime Entrypoint Caller

Add the same plugin id, but include a Python module whose `register()` function
does nothing.

This is rejected. It is a smaller implementation change, but it makes runtime
code exist only to satisfy current loader mechanics. That would be procedural
debt at the exact point where the plugin system should prove its declarative
contract boundary.

### Option C: Hidden Host Or CLI Caller

Let `model-inference invoke` use a built-in host or CLI caller id by default.

This is rejected. It would bypass the explicit caller-plugin rule accepted by
ADR-082 and ADR-083 and would make trusted local authority less inspectable.

### Option D: First-Party Assistant Plugin Now

Create a first-party assistant or chat plugin and use that as the caller.

This is rejected for this slice. A first-party assistant identity will likely
matter later, but it should be designed with conversation, message, memory,
agent, and interaction-stage semantics. The local model caller is only a
minimal caller identity for proving the provider loop.

## Decision

Use Option A.

branespace adopts this boundary:

> The first serious local model caller is a source-catalog first-party plugin
> named `ai.branespace.core.local_model_caller`. It declares only that it
> requires `model.infer`. Activated declarative caller plugins contribute
> manifest-declared capability requirements to the active capability registry
> even without a runtime entrypoint. Provider behavior remains runtime-derived.
> The caller does not create assistant, chat, conversation, default model,
> provider routing, prompt persistence, output persistence, HTTP, or Web Shell
> behavior.

This ADR accepts the local model caller plugin boundary. It does not add a
default caller, assistant plugin, conversation/message branes, memory,
agents, provider defaults, model catalogs, automatic activation, HTTP/Web
Shell model invocation, prompt/output persistence, or provider runtime changes.

## Boundary Rules

### 1. Caller Plugin Identity Is Stable And Explicit

The accepted first-party caller plugin id is:

```text
ai.branespace.core.local_model_caller
```

The plugin may use a human-readable name such as:

```text
Local Model Caller
```

Trusted local model invocation and authority commands must still receive the
caller id explicitly. This ADR does not allow:

- implicit caller selection;
- caller defaults;
- provider defaults;
- model defaults;
- aliases that hide the caller id;
- synthetic host, CLI, or assistant caller ids.

### 2. Manifest Declares Requirements Only

The first manifest must declare:

```text
capabilities.provides: []
capabilities.requires: ["model.infer"]
```

It must not declare:

- runtime entrypoints;
- providers;
- provider handlers;
- connection types;
- settings schema;
- migrations;
- brane types;
- relation types;
- event types;
- projections;
- streams.

The plugin directory should contain only `plugin.json` in the first slice.

### 3. Source-Only Activated Callers Are Active Callers

An activated source-only caller plugin can be an active caller for capability
requirements even if it has no runtime entrypoint.

The app-service runtime loading path may build `ActivePluginDescriptor` values
from activated manifests before or alongside runtime contribution loading.
Those descriptors may include only manifest-declared required capabilities.

This must not make source-only plugins runtime providers. Source-only plugins
must not contribute:

- active provider descriptors;
- provider handlers;
- model authority descriptors;
- lifecycle hook descriptors;
- lifecycle hook handlers.

Plugins without runtime entrypoints may still be reported as having no runtime
entrypoint for diagnostics. That diagnostic state must not erase their
manifest-declared caller requirements after activation.

### 4. Existing Lifecycle Remains Explicit

The local model caller uses the existing plugin lifecycle:

```text
install -> enable -> activate
```

This ADR does not add automatic installation, automatic activation, startup
seeding, hidden bootstrap activation, or special local-model-caller lifecycle
commands.

### 5. Authority Remains Separate

Activating the caller does not grant model authority.

The user or trusted local operator must still grant exact model authority
through ADR-083:

```text
branespace model-inference authority grant
  --caller-plugin-id ai.branespace.core.local_model_caller
  --provider-id ai.branespace.provider.openai.default
  --model-id <model>
```

The existing scoped authority, connection, vault, durable invocation fact, and
provider runtime boundaries remain mandatory.

### 6. No Assistant Or Conversation Semantics

The local model caller is not an assistant.

It must not introduce:

- assistant identity;
- chat sessions;
- conversation branes;
- message branes;
- memory;
- agent runs;
- tools;
- prompt templates;
- prompt persistence;
- output persistence;
- autonomous behavior;
- inbox behavior;
- Web Shell UI.

Those are future plugin-owned boundaries.

### 7. First Real Smoke Path Is Manual And Local

After implementation, the intended manual smoke path is:

```text
branespace init
branespace plugins install ai.branespace.core.local_model_caller
branespace plugins enable ai.branespace.core.local_model_caller
branespace plugins activate ai.branespace.core.local_model_caller
branespace plugins install ai.branespace.provider.openai
branespace plugins enable ai.branespace.provider.openai
branespace plugins activate ai.branespace.provider.openai
branespace connections onboard ... OpenAI api_key ...
branespace connections default-set ...
branespace model-inference authority grant \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <selected OpenAI model>
branespace model-inference invoke \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <selected OpenAI model> \
  --input-text "..."
```

Automated tests must remain deterministic and fake-network. A real OpenAI
smoke run requires user-owned credentials, external network access, and
possible provider cost, so it remains manual/local.

## Consequences

Positive:

- the first real local model path has a serious caller plugin identity;
- the explicit caller rule remains intact;
- source-only caller contracts can participate without fake runtime modules;
- provider behavior remains runtime-derived;
- the OpenAI smoke path can use first-party plugin lifecycle and authority.

Negative:

- runtime loading must distinguish declarative active caller requirements from
  runtime behavior contributions;
- diagnostics must clearly report both source-only active caller contribution
  and skipped runtime entrypoints without confusing operators.

Neutral:

- this does not decide assistant identity;
- future chat, memory, agent, and conversation plugins can use the same caller
  pattern or define narrower caller identities later;
- generic source-only caller support benefits future declarative plugins but
  does not make them providers.

## Implementation Boundary

The next implementation plan should:

- add `plugins/core.local_model_caller/plugin.json`;
- update app-service runtime loading so activated source-only manifests
  contribute `ActivePluginDescriptor` requirements;
- keep provider descriptors, handlers, model authority descriptors, and
  lifecycle hooks runtime-derived;
- add tests proving the source-only caller can receive exact model authority
  and invoke a deterministic model provider after grant;
- add tests proving source-only callers do not become providers;
- add architecture guards for no runtime entrypoint, no provider behavior, no
  default caller, no assistant/chat/conversation behavior, no HTTP/Web Shell
  behavior, and no prompt/output persistence.

The next implementation plan should not:

- modify kernel domain or services;
- add data-layer migrations;
- add provider runtime behavior;
- add model/provider defaults or aliases;
- add automatic plugin activation;
- add assistant, chat, memory, agents, or conversation behavior;
- add HTTP/Web Shell model invocation or authority surfaces;
- add prompt/output persistence.

## Acceptance Criteria

- ADR-084 is accepted before implementation.
- The first-party local model caller plugin is source-only and manifest-only.
- Activated source-only callers can satisfy `plugin_requires()` for declared
  requirements.
- Source-only callers do not register providers, handlers, model authority,
  or lifecycle hooks.
- Existing model authority and invocation commands continue to require an
  explicit caller id.
- Full verification remains deterministic and fake-network.

## Companion Documents

- `docs/superpowers/specs/2026-07-04-local-model-caller-plugin-boundary-design.md`
