# ADR-072: Provider Metadata Facet Boundary

Date: 2026-07-01

## Status

Accepted

Extended by ADR-117: capability-contract package identities and digests are
source compatibility metadata, not provider metadata facets and not runtime
conformance. The active provider descriptor remains unchanged.

Extended by ADR-118: provider contract sidecars are separate host-enriched
runtime identity facts, not provider metadata facets. They do not expand the
four-field active provider descriptor.

## Context

ADR-071 accepted `model.infer` as the first serious model inference capability
boundary. It also stated that real model providers need richer provider
metadata than the current active provider descriptor exposes.

The current active provider descriptor is deliberately small:

```text
provider_id
provider_plugin_id
capability_name
risk_class
```

That shape is appropriate for routing, handler validation, and permission
admission. It is not enough to describe real model providers. A model provider
may need to expose non-secret metadata such as provider class, data-egress
class, supported modalities, streaming support, model families, limits, schema
identity, cost class, settings references, and provenance fields.

The project considered a direct `ModelInferenceProviderProfile` style. That is
too narrow and too early. Future providers may represent storage backends,
robotics devices, browser controllers, calendar systems, generated app
runtimes, local hardware, channels, and unknown plugin-defined capabilities.
Each may need metadata that the core team cannot predict.

This is an object-oriented design problem, not only a model-provider problem.
The base provider descriptor must not grow forever, and the system must not
create one hand-written profile class for every capability family before real
behavior proves the need.

Useful object-oriented patterns point toward a different boundary:

- **Type Object:** contract types and schemas can be represented as data;
- **Extension Object / Facet:** a subject can expose optional typed facets
  without changing the base object;
- **Reflection:** the host can inspect which facets are available and which
  schema they claim;
- **Schema-validated property bags:** values can be dynamic without becoming
  unbounded free-form metadata.

The project needs a disciplined metadata extension pattern before the first
real provider SDK work begins.

## Problem Statement

The project must support metadata that is:

- plugin-defined;
- capability-specific;
- inspectable;
- validated;
- non-secret;
- publishable by runtime plugin instances;
- usable later by diagnostics, policy, routing, settings, model pickers, and
  management surfaces.

At the same time, metadata must not become:

- authority;
- provider activation;
- handler registration;
- permission grants;
- settings values;
- secrets;
- private plugin-to-plugin communication;
- a dumping ground for arbitrary JSON;
- a reason for the generic provider descriptor to absorb every future field.

The wrong shortcut is:

```text
ActiveCapabilityProviderDescriptor(provider_id, ..., supported_modalities, ...)
```

That violates single responsibility and forces every capability provider to
carry model-specific concerns.

A second wrong shortcut is:

```text
ModelInferenceProviderProfile
RoboticsProviderProfile
StorageProviderProfile
CalendarProviderProfile
...
```

That may be useful later for typed SDK convenience, but making those classes
the architectural boundary would turn every new capability family into a core
class-design exercise.

The project needs a contract boundary that allows rich metadata without
bloating the base descriptor or hard-coding every future domain.

## Options Considered

### Option A: Expand `ActiveCapabilityProviderDescriptor`

Add richer fields directly to the current descriptor.

This is rejected. The descriptor would mix routing identity, permission risk,
model selection metadata, provider UI metadata, settings references, and
future domain-specific fields. It would violate single responsibility and
force generic provider consumers to depend on fields they do not use.

### Option B: Add A `ModelInferenceProviderProfile` Class Now

Keep the generic descriptor small, but add a model-specific profile class.

This is rejected as the next architectural boundary. A typed SDK object may be
useful later as a convenience wrapper, but the deeper requirement is not
model-specific. The platform needs a way for plugins to declare and publish
typed metadata facets for provider subjects.

### Option C: Use Unstructured Metadata Dictionaries

Allow providers to attach arbitrary JSON metadata to active descriptors.

This is rejected. Unstructured metadata would quickly become hidden coupling.
Consumers would depend on undocumented keys, values could contain secrets, and
no plugin would own schema compatibility.

### Option D: Introduce Provider Metadata Facets

Keep the active provider descriptor small. Add a future contract family in
which plugins declare metadata facet schemas and runtime plugin instances
publish validated facet values for subjects they own.

This is the chosen option.

## Decision

Use Option D.

branespace adopts this boundary:

> Active provider descriptors remain minimal authority and routing identity.
> Capability-specific provider metadata is represented as plugin-declared,
> schema-described metadata facets. Runtime provider plugins may publish
> validated facet values for providers they own. Facets are inspectable facts,
> not authority.

ADR-072 does not implement manifest fields, runtime APIs, SDK classes,
database tables, HTTP routes, or model provider behavior. It defines the
boundary that future implementation plans must follow.

## Boundary Rules

### 1. Provider Identity Stays Small

`ActiveCapabilityProviderDescriptor` owns provider identity, provider plugin
identity, capability name, and risk class.

It must not absorb model metadata, robotics metadata, settings schemas,
secrets, UI hints, route defaults, model catalogs, cost tables, or other
capability-specific fields.

### 2. Facet Schemas Are Plugin-Declarations

A metadata facet schema is a plugin-authored contract declaration. It names and
describes a metadata shape.

A future source contract may include fields conceptually like:

```text
facet_name
schema_identity
schema
subject_type
owner_plugin_id
compatibility_notes
```

ADR-072 does not choose the manifest field name or schema format. A follow-up
implementation plan must decide the smallest source declaration shape.

### 3. Facet Values Are Runtime Contributions

Facet values come from runtime plugin instances, not from the generic kernel
guessing provider capabilities.

For the first slice, a plugin may publish facet values only for provider ids it
owns. A provider is owned by the runtime plugin whose active provider
descriptor uses the same `provider_plugin_id`.

Future annotation plugins may be allowed to publish metadata about other
subjects, but that requires a separate authority boundary.

### 4. Facets Are Not Authority

Facet values do not:

- register active providers;
- register handlers;
- grant permissions;
- activate plugins;
- choose providers;
- mutate settings;
- create secrets;
- append canonical events by themselves;
- create branes, relations, jobs, runs, or moves.

They may later inform policy, diagnostics, routing defaults, UI choices, and
audit output only through accepted consumers.

### 5. Facet Values Are Non-Secret

Facet values must not contain API keys, OAuth tokens, bearer tokens,
service-account material, local credential paths, passwords, personal contact
data, payment identifiers, or other secret values.

Facet values may reference setting schemas, secret requirements, or secret
reference requirements, but not secret material itself.

### 6. Facets Are Schema-Validated

A facet value must name the schema it claims to satisfy. The host must reject
values that are not JSON-like objects, do not conform to their schema, or
contain fields outside the accepted schema when the schema is closed.

This preserves dynamic extension without accepting unbounded property bags.

### 7. Facets Are Inspectable

Facet schemas and published facet values must be inspectable through future
diagnostic/catalog surfaces.

Inspection should show:

- facet name;
- schema identity;
- subject type;
- subject id;
- publisher plugin id;
- schema owner plugin id;
- value summary or full non-secret value;
- validation status if validation can fail independently.

### 8. Facets Are Scoped To Subjects

ADR-072 focuses on provider metadata facets. The first subject type should be:

```text
provider
```

The pattern may later generalize to plugins, branes, relations, devices,
objects, runs, channels, or generated apps, but a broader metadata substrate is
not accepted by this ADR.

### 9. Typed SDK Classes Are Convenience, Not The Boundary

The future plugin SDK may expose helper classes for declaring schemas or
publishing values. Those classes are implementation conveniences.

The durable architectural boundary is the facet contract:

```text
schema declaration + runtime value contribution + host validation + inspection
```

No caller should need to depend on a concrete `ModelInferenceProviderProfile`
class to understand provider metadata.

### 10. Model Inference Is The First Dogfood Family

`core.models` may later steward a model-inference provider metadata facet
schema for `model.infer` providers.

That model facet may include fields such as provider class, data-egress class,
supported modalities, streaming support, model identities or families, limits,
cost class, request/response schema identity, settings schema references,
secret requirements, and provenance fields.

ADR-072 does not add that schema yet.

## Candidate Vocabulary

ADR-072 does not add contract names or source fields. It reserves possible
future vocabulary for follow-up review:

- contract family: provider metadata facet schema;
- runtime contribution: provider metadata facet value;
- subject type: provider;
- possible model facet schema name: `model.infer.provider_metadata`;
- possible generic source manifest field: name undecided;
- possible runtime host method: name undecided;
- possible inspection projection: name undecided.

Any follow-up must prove the vocabulary fits ADR-064 and does not create
runtime behavior from source discovery alone.

## Non-Goals

ADR-072 does not add:

- Python classes;
- manifest schema fields;
- provider metadata schemas;
- provider metadata values;
- runtime host methods;
- plugin SDK APIs;
- source catalog changes;
- activation changes;
- runtime loading changes;
- capability registry changes;
- handler registration changes;
- provider routing defaults;
- provider selection policy;
- provider/model scoped grants;
- settings schemas;
- settings values;
- secret references;
- secret storage;
- durable tables;
- migrations;
- event types;
- projections;
- streams;
- HTTP routes;
- Web Shell behavior;
- OpenAI, Anthropic, Gemini, Ollama, or local model code;
- provider SDK dependencies;
- model names;
- endpoint names;
- request or response schemas;
- conversation behavior;
- artifacts, embeddings, semantic search, memory, or agents.

## Consequences

The project does not proceed to a `ModelInferenceProviderProfile` class. It
first defines a general provider metadata facet boundary.

The next design work should decide the smallest source and runtime contract
shape for:

1. declaring provider metadata facet schemas as inert plugin-authored data;
2. publishing provider metadata facet values from runtime provider plugins;
3. validating that a publisher owns the provider subject;
4. validating facet values against declared schemas;
5. inspecting facet schemas and active facet values.

The main cost is one more abstraction boundary before provider implementation.
The benefit is that model providers, robotics providers, storage providers,
and future unknown plugin families can describe themselves without bloating the
generic provider descriptor or forcing the kernel to know every domain.
