# Provider Metadata Facet Boundary Design

Date: 2026-07-01

## Status

Drafted for review. Companion to ADR-072.

## Target ADR

ADR-072: Provider Metadata Facet Boundary

## Goal

Define how provider plugins can describe capability-specific metadata without
expanding the generic active provider descriptor or introducing one profile
class per capability family.

The design answers one question:

```text
How can branespace support arbitrary provider metadata while preserving SOLID
boundaries, plugin ownership, validation, and inspection?
```

The answer is:

```text
provider identity = small active descriptor
metadata shape    = plugin-declared facet schema
metadata value    = runtime plugin contribution for owned provider
authority         = capability registry + permission policy + handlers
inspection        = metadata facet catalog/projection
```

## Current State

The current active provider descriptor contains:

```text
provider_id
provider_plugin_id
capability_name
risk_class
```

That descriptor is used by routing, active capability lookup, provider handler
validation, permission admission, preflight, traces, and runtime inspection.

The current source manifest schema supports:

```text
capabilities
brane_types
relation_types
event_types
projections
streams
settings_schema
```

It does not support facet schema declarations.

The current runtime host lets plugin code register active capability provider
descriptors and provider handlers. It does not let plugins publish metadata
facet values.

The repository now has a source-only `core.models` manifest that declares:

```text
capability: model.infer
risk_class: high
```

That manifest is inert and has no runtime entrypoints or active providers.

## Design Pressure

ADR-071 needs provider metadata before real model providers can be implemented.
For example, `model.infer` providers may need to describe:

- provider class;
- data-egress class;
- supported modalities;
- streaming support;
- model identities or families;
- input and output limits;
- cost or budget class;
- request and response schema identity;
- settings schema reference;
- secret reference requirements;
- provenance fields.

Other future providers will need unrelated metadata:

- robotics plugins may expose actuator classes, sensor classes, coordinate
  frames, emergency-stop capability, or telemetry rates;
- object store plugins may expose locality, durability class, quota class, or
  content-addressing support;
- channel plugins may expose delivery guarantees, attachment limits, or human
  contact semantics;
- generated app runtimes may expose sandbox class, resource limits, or render
  surfaces.

The kernel cannot predict all of these fields.

## OOP Principles

### Single Responsibility

`ActiveCapabilityProviderDescriptor` should keep one responsibility: identity
and routing metadata for an active provider. It should not become a generic
metadata record.

### Open/Closed

Adding a new provider metadata family should not require modifying the generic
descriptor, router, registry, or permission broker data type.

### Liskov Substitution

Generic provider consumers should not receive specialized provider subclasses
with hidden preconditions. A provider remains a provider. Its optional metadata
is discovered through facets.

### Interface Segregation

Consumers should depend only on the metadata facet they need. A model picker
may read model facets; a permission diagnostic may read egress facets; a
robotics dashboard may read robotics facets. None should require one enormous
provider profile.

### Dependency Inversion

Callers should depend on capability contracts and metadata facet schemas, not
concrete provider plugin implementations or SDK classes.

## Design Recommendation

Use provider metadata facets.

A provider metadata facet has two distinct parts:

1. **Facet schema declaration**
   - plugin-authored;
   - inert during source discovery;
   - names a metadata shape;
   - owns compatibility guidance.

2. **Facet value contribution**
   - published by a runtime plugin instance;
   - attached to a subject such as a provider id;
   - validated against a declared schema;
   - inspectable;
   - non-secret;
   - not authority.

For the first accepted slice, restrict subject type to providers.

## Conceptual Shape

This is conceptual vocabulary, not an implementation schema:

```text
ProviderMetadataFacetSchema
  facet_name
  schema_identity
  owner_plugin_id
  subject_type = provider
  schema
  compatibility_notes

ProviderMetadataFacetValue
  subject_type = provider
  subject_id = provider_id
  facet_name
  schema_identity
  publisher_plugin_id
  value
```

The future implementation does not need to use these exact class names.
Classes may exist as SDK conveniences, but the contract is the schema/value
boundary.

## Ownership Rules

### Schema Owner

The schema owner plugin declares and stewards the facet schema.

For model inference, a likely owner is:

```text
ai.branespace.core.models
```

for a model provider metadata facet associated with `model.infer`.

Provider plugins may also declare their own facet schemas when the metadata
shape is provider-specific or integration-specific.

### Value Publisher

The value publisher is the runtime plugin instance that contributes the facet
value.

For the first slice, it may publish metadata only for provider ids it owns.
Ownership means:

```text
facet_value.publisher_plugin_id == active_provider.provider_plugin_id
facet_value.subject_id          == active_provider.provider_id
```

Publishing metadata about another plugin's provider is deferred.

### Host

The host validates:

- the provider subject exists;
- the publisher owns the provider subject;
- the facet schema exists;
- the facet value claims the correct schema identity;
- the value is JSON-like;
- the value conforms to the declared schema;
- the value contains no known secret-shaped fields when a guard can detect
  them;
- the facet value does not register authority or handlers.

### Consumer

Consumers may inspect facet values. They may later use them for diagnostics,
policy explanation, routing defaults, model picker choices, budget warnings,
or management surfaces only through separately accepted behavior.

## Source Versus Runtime

Source declarations and runtime contributions must stay separate.

Source facet schema declaration:

```text
plugin.json -> inert contract data
```

Runtime facet value contribution:

```text
loaded plugin instance -> host context -> validated active facet value
```

Source discovery must not create facet values. Runtime loading must not invent
schemas that are not declared or otherwise accepted by a future schema
contract.

## What This Avoids

This design avoids:

- adding model-specific fields to `ActiveCapabilityProviderDescriptor`;
- adding a required `ModelInferenceProviderProfile` class;
- accepting arbitrary unvalidated metadata dictionaries;
- using settings as metadata;
- using metadata as authority;
- coupling model provider plugins to conversation, Web Shell, or model picker
  implementation details.

## First Model Inference Use

The first dogfood facet family could be a model inference provider metadata
facet.

Candidate schema name:

```text
model.infer.provider_metadata
```

Candidate fields, for later review:

```text
provider_class
data_egress_class
supported_input_modalities
supported_output_modalities
supports_streaming
model_families
input_limit_class
output_limit_class
cost_class
request_schema_identity
response_schema_identity
settings_schema_reference
secret_requirement_references
provenance_fields
```

These fields are not accepted by this design. They illustrate why a facet
schema is needed.

## Options

### Option A: Generic Descriptor Expansion

Rejected. It violates single responsibility and interface segregation.

### Option B: Model-Specific Profile Class

Rejected as the architectural boundary. A future SDK may expose typed helpers,
but the contract must be schema-driven and plugin-extensible.

### Option C: Unstructured Metadata Map

Rejected. It provides extension but lacks ownership, validation,
compatibility, and inspection discipline.

### Option D: Provider Metadata Facets

Recommended. It keeps provider identity small while allowing plugin-owned
metadata shapes and runtime-published values.

## Review Questions

Before implementation planning, answer:

1. Should the first implementation support only provider subjects?
2. Should facet schema declarations live in a new source manifest field or in
   an existing contract family such as projections or streams?
3. Should a facet schema require a JSON Schema-like value immediately, or can
   the first slice use a smaller closed object schema contract?
4. Should facet values be accepted only from plugins that own the provider
   subject?
5. Should runtime facet values be durable events, process-local inspection
   state, or both?
6. Should active provider inspection expose facet values immediately, or should
   facets get a separate catalog?
7. Which secret-shaped metadata guards are necessary before provider plugins
   can publish facet values?

## Explicit Deferrals

Do not design these yet:

- provider SDK calls;
- real model provider plugins;
- OpenAI, Anthropic, Gemini, Ollama, or local model behavior;
- provider settings mutation;
- secret storage;
- secret runtime access;
- provider/model scoped grants;
- budget policy;
- routing defaults;
- model picker UI;
- conversation contracts;
- durable model invocation;
- streaming transport;
- HTTP routes;
- Web Shell behavior;
- metadata annotations by third-party observer plugins;
- marketplace or untrusted plugin sandboxing.

## Verification Expectations

This docs-only step should verify:

```text
git status --short --branch
git diff --check
```

If the docs are committed, also verify:

```text
git log --oneline -5
```

No Python, HTTP, npm, provider SDK, or network verification is required because
this design must not change runtime behavior.

## Proposed Next Step

After review, write an implementation plan for the smallest accepted facet
slice. The likely first slice is still source-only: declare a facet schema
contract family or source manifest field, then guard that source discovery
remains inert. Runtime facet value publication should follow only after the
source schema boundary is accepted.
