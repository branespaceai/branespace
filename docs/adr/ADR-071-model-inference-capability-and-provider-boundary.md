# ADR-071: Model Inference Capability And Provider Boundary

Date: 2026-07-01

## Status

Accepted

## Context

A read-only consolidation pass after ADR-070 reported that package boundaries
were holding, the kernel remained abstract, source plugin discovery remained
inert, HTTP mutation surfaces remained constrained, and no chat, model,
artifact, or 3D scene behavior had leaked into the kernel. This records the
evidence available to ADR-071; it is not a claim that an external or
unpersisted audit checklist was exhaustively completed. The decision below
does not depend on such a claim.

The founder requirements now stress the architecture against the first real
product loop:

```text
human input
-> conversation plane
-> model or agentic inference
-> durable response/output
-> possible artifact and visualization projection
-> continued conversation
```

Long term, branespace should support multimodal model providers that can turn
many input types into many output types. In practical near-term terms, the
first serious model work is expected to support official OpenAI, Anthropic, and
Google Gemini APIs, while preserving room for local open-source models, user
owned remote runtimes, future provider APIs, and third-party providers.

That consolidation pass reported that the current substrate pointed in the
right direction:

- capability providers can coexist;
- runtime provider loading is separate from source discovery;
- provider routing is explicit and treats ambiguity as unresolved;
- permission risk comes from provider contracts, not caller input;
- provider implementations can live in plugins.

It also found that the substrate is not ready for a serious LLM provider
implementation without a boundary decision. The current provider descriptor is
too thin, permission grants are not provider/model scoped, secrets have no real
vault lifecycle, capability invocation is synchronous and JSON-only, and model
selection defaults do not yet have a kernel-mediated policy home.

Starting provider SDK calls now would turn these missing boundaries into
procedural adapter code. This ADR defines the model inference boundary before
any OpenAI, Anthropic, Gemini, Ollama, local model, chat, agent, Web Shell, or
3D behavior is implemented.

## Problem Statement

Model inference is not a chat feature. It is a policy-gated capability
contract that conversation plugins, agentic engines, memory systems, artifact
processors, generated apps, and future shell surfaces may request.

The dangerous shortcut is:

```text
conversation UI -> concrete OpenAI/Anthropic/Gemini code -> response text
```

That shape would hide provider choice, credentials, cost, privacy, request
schema, streaming behavior, and output provenance inside one feature path.

The required shape is:

```text
caller plugin
-> model inference capability contract
-> kernel-mediated routing and policy
-> selected provider plugin
-> durable invocation facts/streams/traces
-> branes, messages, artifacts, or projections created by later contracts
```

The project must define:

- what a model inference contract means;
- how provider plugins describe their models and behavior;
- how credentials and provider settings remain local and secret-safe;
- how permissions account for provider, model, egress, locality, and budget;
- how streaming and long-running calls avoid ephemeral HTTP/UI state;
- how first-party provider plugins dogfood the same contracts as third-party
  providers.

## Options Considered

### Option A: Implement A Combined Cloud LLM Plugin Now

Create one runtime plugin that directly calls OpenAI, Anthropic, and Gemini.

This is rejected as the immediate next step. It would produce visible progress,
but it would force unresolved decisions about secrets, provider-scoped grants,
model metadata, streaming, retry/cancellation, budget policy, and provider
defaults into adapter code. It would also risk making one first-party cloud
plugin the hidden owner of model inference.

### Option B: Start With Conversation UI And Add Model Calls Later

Define conversation branes and Web Shell prompt UI first, then connect a model
provider behind it.

This is rejected. Conversation is central, but a conversation plane without a
clean model capability boundary will either hard-code a provider path or invent
temporary model-call behavior that later has to be removed.

### Option C: Define Model Inference Capability And Provider Boundary

Define the smallest architecture boundary for model inference before provider
implementation. This includes contract vocabulary, provider metadata, secret
references, policy scope, durable invocation, and first-party provider
constraints. It does not add runtime behavior.

This is the chosen option.

### Option D: Build Secrets And Provider Settings First

Implement local secret storage and plugin settings mutation before defining
model inference.

This is rejected as the whole next step. Secrets are necessary, but their
shape depends on what provider plugins need and how settings, permission
policy, and runtime host context will expose credentials.

### Option E: Build Durable Streaming Invocation First

Implement generic streaming capability invocation before model contracts.

This is rejected as the whole next step. Streaming is necessary for real
models, but a generic stream subsystem should be driven by concrete model,
agent, artifact, and shell requirements rather than invented in isolation.

## Decision

Use Option C.

branespace adopts this boundary:

> Model inference is a provider-agnostic, policy-gated capability contract.
> Provider plugins implement it. The kernel mediates provider selection,
> permission policy, secret-safe host access, durable invocation facts, and
> inspection. Conversation, agent, artifact, memory, and visualization behavior
> are separate plugins and projections over the resulting durable facts.

This ADR does not add a manifest declaration yet, but it reserves the next
design direction:

```text
model.infer
```

as the preferred first model inference capability contract name, subject to a
follow-up implementation plan. The name means multimodal model inference in
the broad sense: a caller asks a selected model provider to transform supplied
input into model output under policy. It does not mean chat ownership, provider
ownership, conversation state, memory retrieval, artifact creation, embedding
generation, tool execution, or UI behavior.

## Boundary Rules

### 1. Model Inference Is A Capability Contract

`model.infer` should be treated as an effect capability, not as a route, UI
component, service singleton, or direct provider API.

Callers request the capability by contract. They must not import provider
runtime modules, select providers through private plugin state, downgrade risk,
or bypass permission policy.

### 2. Providers Are Plugins, Not Kernel Integrations

OpenAI, Anthropic, Gemini, Ollama, local runtimes, user-owned remote runtimes,
and future providers must be provider plugins or provider-pack plugins.

The kernel must not import provider SDKs, know provider endpoint details, own
provider credential formats, or contain provider-specific model lists.

### 3. First-Party Providers Dogfood The Same Boundary

First-party provider implementations may be excellent defaults, but they must
register ordinary provider descriptors and request ordinary host services.

A first-party provider pack may group multiple official providers for dogfood
speed only if each provider has a distinct provider identity, settings scope,
secret references, model metadata, policy surface, and provenance. The
architecture should remain open to splitting OpenAI, Anthropic, Gemini, Ollama,
and other providers into separate plugins without changing callers.

### 4. Provider Descriptors Need More Than Risk

The current runtime descriptor shape is sufficient for probes but not for real
models.

A future model provider descriptor must be able to expose at least:

- capability name;
- provider id;
- provider plugin id;
- risk class;
- provider class such as cloud, local runtime, local hardware, or user-owned
  remote hardware;
- supported input and output modalities;
- streaming support;
- tool/function-calling support when accepted later;
- model identities or model-family identities;
- context-window or input-size limits where known;
- output limits where known;
- cost or budget classification where known;
- privacy/data-egress classification;
- request and response schema identity;
- settings schema reference;
- secret reference requirements;
- provenance fields that should be recorded with invocations.

This metadata must not be smuggled through arbitrary settings or private
runtime state.

### 5. Secrets Are Not Provider Settings Values

Provider API keys, OAuth tokens, service-account material, and similar
credentials must never be stored as ordinary settings values.

Provider settings may reference credentials through `SecretRef` values. A real
provider implementation requires a local secret lifecycle and a host-mediated
runtime credential access boundary so a plugin can use only the credentials it
is authorized to use.

ADR-071 does not implement that vault.

### 6. Permission Scope Must Include Provider And Model Context

Permission policy for real model inference must be more specific than:

```text
caller + capability + risk
```

A model permission decision should be able to account for:

- caller plugin id;
- capability name;
- selected provider id;
- selected model id or model role;
- provider class and data-egress class;
- locality expectation;
- budget or cost class;
- input sensitivity or artifact/privacy scope when available;
- whether streaming, tool use, file input, image input, or external retrieval
  is involved.

The user should be able to understand what provider/model/data-egress scope a
grant covers. A grant for one provider/model scope must not silently authorize
every future provider that exposes the same capability and risk class.

### 7. Provider Selection Is Policy, Not UI State

Explicit provider selection remains valid. Ambiguous provider selection should
remain unresolved unless policy or a scoped default selects a provider.

Future provider/model defaults should be kernel-mediated policy facts or
projections scoped by user, workspace, brane, conversation, role, or task.
Examples of model roles include fast response, strong reasoning, vision,
embedding, local-only, and low-cost. Those roles are not added by this ADR.

The Web Shell, conversation plane, and agentic engine must not store private
provider routing defaults that other plugins cannot inspect.

### 8. Serious Model Calls Need Durable Invocation Facts

The existing synchronous capability invocation path is acceptable for probes.
Real LLM calls need durable facts and inspectable traces.

A future model invocation should record enough data to inspect, replay where
policy allows, debug, budget, and attribute outputs:

- caller plugin id;
- requested capability;
- requested provider id or routing/default-binding input;
- selected provider id and provider plugin id;
- selected model id or model role;
- request schema version;
- input summary and safe provenance references;
- streaming state where relevant;
- provider response id where supplied;
- token or usage counts where supplied;
- latency and failure metadata;
- cost/budget metadata where available;
- cancellation, timeout, and retry state when accepted later.

Streaming deltas, final responses, and generated artifacts should become
durable events, streams, projections, branes, or artifact relations through
separate accepted contracts.

### 9. Conversation And Agentic Behavior Stay Separate

`model.infer` does not create conversation messages, update conversation
threads, decide agent moves, retrieve memory, create artifacts, or render UI.

Conversation plugins and agentic engine plugins may call model inference and
then create their own durable facts under their own accepted contracts.

This preserves the founder requirement that the conversation plane is an
interaction stage composed from plugins, not a single hard-coded chat product.

### 10. Official Provider APIs Are Implementation-Time Dependencies

Provider implementations should use the provider's official API or official
SDK shape current at implementation time. ADR-071 does not pin endpoint names,
SDK package names, request payloads, model names, or streaming protocols.

Any implementation plan for OpenAI, Anthropic, Gemini, Ollama, or another
provider must review the current official provider documentation before
coding.

## Candidate Contract Vocabulary

ADR-071 does not add manifest declarations. It reserves possible future
contract names for follow-up review:

- capability: `model.infer`;
- future capability: embedding generation, name undecided;
- future capability: model listing or model metadata refresh, name undecided;
- future projection: active model providers or model provider catalog, name
  undecided;
- future projection: provider/model binding defaults, name undecided;
- future event: model invocation requested/started/streamed/completed/failed,
  names undecided;
- future stream: model output stream, name undecided.

If a follow-up ADR chooses exact names, it must prove they fit ADR-064 and do
not create runtime behavior from source discovery alone.

## Non-Goals

ADR-071 does not add:

- provider plugin manifests;
- runtime provider implementations;
- OpenAI, Anthropic, Gemini, Ollama, or local model code;
- provider SDK dependencies;
- network calls;
- model names;
- endpoint names;
- request or response schemas;
- streaming runtime;
- event stream storage;
- durable model invocation tables;
- settings mutation;
- secret storage;
- secret read APIs;
- OAuth flows;
- provider routing defaults;
- provider/model scoped grants;
- budget enforcement;
- conversation contracts;
- chat UI;
- prompt input;
- model picker UI;
- file upload;
- memory retrieval;
- artifact creation;
- embedding generation;
- semantic search;
- Web Shell controls;
- 3D scene behavior;
- marketplace or untrusted plugin sandboxing.

## Consequences

The project does not proceed directly to an LLM provider plugin. It first
creates a model inference boundary strong enough to survive real providers.

The next design work should be small and ordered:

1. model inference capability contract and provider descriptor metadata;
2. provider settings and secret-reference boundary;
3. provider/model scoped permission policy;
4. durable and streaming invocation boundary;
5. first trusted provider implementation plan.

Only after those boundaries are coherent should branespace implement official
OpenAI, Anthropic, and Gemini provider calls. The first implementation should
prefer one provider path first, then add sibling providers once the contract is
proven, unless a separate implementation plan justifies a first-party
provider-pack slice.

The main cost is slower visible progress. The benefit is that the first real
LLM loop will strengthen the kernel/plugin substrate instead of bypassing it.
