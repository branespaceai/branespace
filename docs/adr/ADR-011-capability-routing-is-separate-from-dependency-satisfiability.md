# ADR-011: Capability Routing Is Separate From Dependency Satisfiability

Date: 2026-06-17

## Status

Accepted

## Context

Activation preflight needs to verify that enabled plugins can have their
declared capability requirements satisfied. This must not be confused with
choosing a concrete provider for a runtime request.

Multiple plugins must be able to provide the same capability contract. For
example, OpenAI, Anthropic, Google Gemini, AWS Bedrock, local Ollama, and other
model-provider plugins may all provide an LLM chat or inference capability.
Coexistence is required, not an ambiguity error.

Some future plugins will also require multiple providers for the same broad
domain at different quality, latency, cost, privacy, or modality points. A
single plugin may need a fast local model for summarization, a stronger hosted
model for reasoning, a vision-capable model for images, and a separate embedding
provider for retrieval.

## Decision

Capability dependency satisfiability and runtime provider routing are separate
concerns.

Activation preflight may validate that a required capability has at least one
enabled, activation-valid, dependency-satisfiable provider candidate. A provider
candidate whose own required capabilities are unavailable must not make
downstream consumers look eligible. Preflight must not choose a provider,
populate `ActiveCapabilityRegistry`, grant permissions, import runtime modules,
or treat multiple valid provider candidates as an error.

Preflight dependency solving is a bounded fixed-point check over the finite set
of activation-valid candidates. Self-provided requirements and mutual capability
cycles may be contract-satisfiable at this phase, but that does not prove a
safe activation order or runtime startup behavior.

Runtime provider selection is a future capability-routing subsystem. It must be
able to support:

- explicit provider selection by plugin id where policy allows it;
- user, workspace, or brane-local defaults;
- role-specific bindings for one consuming plugin, such as fast summarization
  model, strong reasoning model, vision model, embedding model, or local-only
  model;
- routing by model preference, cost, latency, privacy, locality, modality, and
  risk policy;
- policy evaluation against the selected provider's active capability
  descriptor.

The permission broker must continue to derive effective risk from the selected
active provider descriptor. A caller must not provide the effective risk class
for a request.

## Consequences

Preflight can block missing capability dependencies without blocking normal
multi-provider coexistence.

Provider ambiguity is not a plugin activation problem. It becomes a runtime
routing problem only when a concrete capability request needs a provider and no
policy, binding, or explicit request field can select one safely.

Future activation, runtime, and permission work must preserve this separation.
They must not collapse capability declarations, active provider registration,
provider routing, and permission grants into one mechanism.
