# ADR-004: Plugin Communication Is Kernel-Mediated

Date: 2026-06-08

## Status

Accepted

Amended in place on 2026-07-28: the initial four exact versioned
`branespace.plugin_api` leaves established the only approved Core import
surface for external production plugin artifacts.

Amended by ADR-124 on 2026-08-14 to admit one kernel-mediated,
operation-scoped construction flow over immutable candidate generations before
an exact sink. The host seals source support, participants, order, authority,
failure, the mandatory gate, and the sink; this creates no ambient
interception, direct plugin coupling, shared mutation, or durable truth.

Amended by ADR-139 on 2026-08-24 to add one fifth exact versioned plugin-author
leaf for the closed immutable `capability.provider_failure.v1` alternate
provider outcome. It exposes neither a generic result channel nor arbitrary
exception, diagnostic, registry, service, or authority access.

Amended by ADR-136 on 2026-08-23, with facade alignment recorded on
2026-08-25, to add one sixth exact versioned plugin-author leaf for the
contextual model-inference contract. It exposes only exact contract objects
and bounds, with no artifact access or materialization, egress authority,
routing, registry, generic invocation, or broader SDK surface.

## Context

branespace must allow plugins to complement, substitute, and compose with one
another without turning the product into a graph of private integrations.
Direct plugin coupling would create hidden authority, dependency cycles,
load-order behavior, fragile feature owners, and shared state that the kernel
cannot validate or audit.

## Decision

All inter-plugin composition crosses the **Interaction Membrane**:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

The membrane consists of versioned and inspectable events, branes, relations,
capabilities, projections, policies, and streams. Settings schemas, contract
packages, compatibility references, and runtime contract sidecars may describe
these contracts, but such data is inert by itself: it creates no activation,
binding, routing, authority, invocation, or runtime-conformance proof.

Plugins must not communicate through:

- direct imports or calls into another plugin's runtime;
- hidden globals, shared mutable implementation state, or private service
  locators;
- direct reads or writes of another plugin's tables or private storage;
- provider-specific request fields or private routing knowledge when a stable
  capability contract is sufficient; or
- load-order overrides, monkey-patching, or unscoped supersession.

No user-facing feature has a privileged implementation owner. Plugins own
contract declarations, runtime contributions, projections, and facts. Features
emerge by composing those contributions over branes. A contract owner is a
schema steward responsible for compatibility and provenance, not the exclusive
provider, renderer, or consumer of that contract.

## Composition Rules

The membrane admits these forms of composition:

- **Declarations:** source manifests may declare only contract families that
  the closed manifest vocabulary and parser currently admit. A future
  namespaced family requires an accepted owner, schema or compatibility
  definition, provenance, risk metadata where effects are involved, and an
  explicit parser evolution. There is no generic `extension_contracts` escape
  hatch. Every declaration remains inert until the accepted lifecycle and
  runtime paths admit it.
- **Durable facts:** plugins may append validated events and create or relate
  branes through host services. Contributions are additive and monotonic by
  default. Destructive or irreversible behavior requires explicit policy,
  coordination, and audit.
- **Capabilities:** a caller requests a typed semantic effect. Multiple
  compatible providers may coexist. Explicit routing or binding policy selects
  a provider; caller code does not import or privately select one. Effective
  risk comes from the admitted provider contract, never caller input.
- **Projections:** plugins may publish replaceable views over canonical truth.
  A projection is never canonical merely because a shell renders it.
- **Streams:** transient token, media, or telemetry flow may use a mediated
  stream contract, but a stream must not become hidden durable truth.
- **Scoped selection or supersession:** policy may select or supersede a
  contribution for an explicit subject and scope. The decision must be visible,
  attributable, and auditable, and must not delete the superseded fact.

Runtime reactions must carry enough provenance and causality for audit,
idempotency, replay safety, budget enforcement, and loop prevention. A plugin
that performs meaningful long-running work must represent it through durable
events or jobs, runs, and moves rather than hidden process state.

Composite and agentic plugins follow the same rule. An engine may choose a
dynamic number and order of actions, agents, models, memory operations, tools,
or computer resources within host policy and budget. Each independent role is
bound through a finite, typed, operation-scoped contract; engine-local abstract
classes, registries, and algorithms remain plugin implementation details. A
composite plugin receives neither a generic capability invoker nor ambient
knowledge of concrete downstream providers.

## In-Place Amendment — 2026-07-28: Versioned Plugin-Author Imports

**Old rule:** ADR-004 required contract-mediated composition but did not name a
supported Python import surface through which an external production plugin
artifact could use the exact Core-owned objects that implement an admitted
contract. Private `branespace.kernel.*` paths therefore remained physical
implementation details rather than approved plugin dependencies.

**New rule:** Core exposes only the following closed, versioned
`branespace.plugin_api` leaves as supported import aliases for external
production plugin artifacts:

| Versioned leaf | Exact aliases |
| --- | --- |
| `branespace.plugin_api.contracts.models.infer_v1` | `MODEL_INFER_CAPABILITY_NAME`, `MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID`, `MODEL_INFER_CONTRACT_ID`, `MODEL_INFER_CONTRACT_DIGEST`, `MODEL_INFER_REQUEST_SCHEMA_ID`, `MODEL_INFER_RESPONSE_SCHEMA_ID`, `ModelInferenceContractValidationError`, `ModelInferenceRequest`, `ModelInferenceResponse`, `selected_model_id` |
| `branespace.plugin_api.contracts.models.infer_contextual_v1` | `MODEL_INFER_CAPABILITY_NAME`, `MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID`, `MODEL_INFER_CONTEXTUAL_CONTRACT_ID`, `MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST`, `MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID`, `MODEL_INFER_RESPONSE_SCHEMA_ID`, `ContextualModelInferenceContractValidationError`, `ContextualModelInferenceRequest`, `ModelInferenceResponse`, `MAX_CONTEXTUAL_ARTIFACTS`, `MAX_CONTEXTUAL_ARTIFACT_BYTES`, `MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES` |
| `branespace.plugin_api.contracts.models.embed_v1` | `MODEL_EMBED_CAPABILITY_NAME`, `MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID`, `MODEL_EMBED_CONTRACT_ID`, `MODEL_EMBED_CONTRACT_DIGEST`, `ModelEmbeddingContractValidationError`, `ModelEmbeddingRequest`, `ModelEmbeddingResponse`, `ModelEmbeddingVectorSpace`, `validate_model_embed_response_for_vector_space` |
| `branespace.plugin_api.contracts.computer.trusted_host_v1` | `COMPUTER_EXECUTE_CAPABILITY_NAME`, `COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID`, `COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID`, `COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST`, `COMPUTER_EXECUTE_REQUIRED_RISK_CLASS`, `COMPUTER_EXECUTE_MAX_STREAM_BYTES`, `COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION`, `ComputerExecutionRequest`, `ComputerExecutionResponse`, `COMPUTER_EXECUTION_LIMITS_SCHEMA_ID`, `COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID`, `ComputerExecutionLimits`, `ComputerResourceAffordances`, `ComputerResourceDescriptorDeclaration`, `ComputerResourceShellProfile` |
| `branespace.plugin_api.runtime.computer.execution_v1` | `ComputerExecutionProviderContext` |
| `branespace.plugin_api.runtime.provider_failure_v1` | `CapabilityProviderFailure`, `CapabilityProviderFailureCode` |

Every named export is the exact underlying Core object, not a copy, subclass,
wrapper, or independently maintained constant. Each versioned leaf declares a
closed `__all__`; every intermediate `plugin_api` package declares an empty
`__all__` and provides no convenience re-export. Core production code outside
`branespace.plugin_api` must not import the facade or any descendant: the
dependency direction is external plugin artifact to versioned facade leaf to
canonical private Core owner. External production plugin artifacts must not
import any `branespace.kernel.*` path; their only approved Core plugin-author
import surface is the six exact versioned leaves above.

This is a narrow import facade, not a broad plugin SDK. It exposes no generic
`RiskClass`, registry, loader, mounted runtime, app service, store, port,
authority object or sealer, generic invoker, service locator, or parent-package
aggregate. Import success and exact object identity prove only availability of
the approved alias. They grant no source trust, activation, compatibility,
artifact identity, semantic or runtime conformance, provider registration,
binding, routing, policy decision, permission, authority, or invocation.

ADR-139's fifth leaf is the sole closed alternate provider-outcome value. A
handler success still uses its exact capability response contract. The value
contains only one fixed enum member and creates no free-form diagnostic,
exception side channel, provider-health claim, retry right, or generic plugin
SDK. All other non-contract objects and arbitrary exceptions retain their
existing rejection or collapse semantics.

**Reason:** deployed provider artifacts need stable access to exact shared
contract identities while Core's private package topology evolves. A closed
alias-only edge surface removes their dependency on physical kernel layout
without duplicating contract objects, creating a second invocation path, or
weakening the Interaction Membrane.

## Amendment — ADR-136 Contextual Model Contract Facade (2026-08-25)

**Old rule:** the five then-current leaves did not expose ADR-136's additive
`model.infer.contextual.v1` objects. A conforming external contextual provider
would therefore have needed a private Core import or a duplicate contract
object, both of which violate this decision.

**New rule:**
`branespace.plugin_api.contracts.models.infer_contextual_v1` is the sixth and
only additional leaf. Its closed exports are the exact canonical contextual
request, unchanged response, identities, validation error, and material
bounds named in the table above. It provides no artifact reader, object-store
handle, materializer, connection, secret, egress grant, provider route,
registry, invoker, or generic plugin context. Import availability alone proves
neither provider compatibility nor authority, disclosure admission, native
encoding correctness, or successful materialization.

## Consequences

The kernel mediates contracts and authority without absorbing feature behavior.
Plugins remain replaceable, multiple providers and projections can coexist, and
shared history stays inspectable.

The tradeoff is explicit composition machinery: plugins must publish durable
facts or request named capabilities instead of making convenient private calls.
That cost is necessary to keep a large plugin ecosystem policy-gated and to
prevent first-party plugins from acquiring privileges unavailable to third
parties.
