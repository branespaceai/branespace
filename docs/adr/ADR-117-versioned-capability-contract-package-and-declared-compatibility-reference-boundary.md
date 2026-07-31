# ADR-117: Versioned Capability Contract Package And Declared Compatibility Reference Boundary

Date: 2026-07-11

## Status

Accepted

Accepted on 2026-07-11.

Normative companion: docs/superpowers/specs/2026-07-11-capability-contract-package-and-declared-compatibility-reference-boundary.md

Builds on ADR-016, ADR-097, and ADR-115. ADR-118 adds exact runtime artifact
identity and provider contract sidecars without making source declarations
authority or binding.

Clarified on 2026-07-26: ADR-123 accepts one exact dynamic sequential agent
profile but does not publish its ADR-117 capability-contract package. A
provider still cannot claim or execute that profile until the exact package,
independently reproduced digests, sidecars, pins, and conformance evidence
exist. This clarification does not change ADR-117's package boundary.

## Context

An unversioned capability family such as `model.infer` or `agent.run` is enough
for coarse provider registration. It is not enough for independently released
plugins to identify the exact request, response, and semantic contract they
implement or require. Plugin package versions cannot stand in for capability
contract versions because the two evolve independently.

A source manifest also cannot prove provider conformance. One plugin release
may register several runtime providers, and source declarations identify
neither an exact provider nor the exact bytes executing for it. Source data can
declare compatibility intent; runtime identity and authority require separate
facts.

Contract identity must include semantic behavior as well as payload shape.
Authority, effects, side effects, errors, lifecycle, cardinality, provenance,
and cancellation can change compatibility even when request and response JSON
schemas do not.

## Decision

branespace accepts three inert, inspectable source-manifest concepts:

1. a versioned capability contract package declared by its steward;
2. a provided-capability compatibility reference declared for one capability
   a plugin provides; and
3. a required-capability contract requirement declared for one capability a
   plugin requires.

A package commits to:

```text
declared steward plugin id
unversioned capability-family name
versioned contract id
versioned bounded semantic profile
versioned request schema
versioned response schema
```

The normative companion fixes the exact manifest grammar, closed schema
language, canonical-byte protocol, digest envelopes, limits, catalog records,
and failure codes.

The conceptual source shape is:

```json
{
  "capabilities": {
    "contracts": [
      {
        "contract_id": "model.infer.v1",
        "capability_name": "model.infer",
        "semantic_profile": {
          "profile_id": "model.infer.semantics.v1",
          "media_type": "text/markdown;charset=utf-8",
          "document": "Normative semantic clauses..."
        },
        "request_schema": {
          "schema_id": "model.infer.request.v1",
          "schema_language": "branespace.closed_json_schema.v1",
          "schema": {}
        },
        "response_schema": {
          "schema_id": "model.infer.response.v1",
          "schema_language": "branespace.closed_json_schema.v1",
          "schema": {}
        }
      }
    ],
    "provides": [
      {
        "name": "model.infer",
        "risk_class": "high",
        "contract_references": [
          {
            "steward_plugin_id": "ai.branespace.core.models",
            "contract_id": "model.infer.v1",
            "contract_digest": "sha256:..."
          }
        ]
      }
    ],
    "requires": ["model.infer"],
    "contract_requirements": [
      {
        "name": "model.infer",
        "accepts": [
          {
            "steward_plugin_id": "ai.branespace.core.models",
            "contract_id": "model.infer.v1",
            "contract_digest": "sha256:..."
          }
        ]
      }
    ]
  }
}
```

All new sections are optional. A manifest that omits them retains its prior
parsed meaning and activation-manifest digest representation, subject to the
accepted manifest size and scalar-validity limits. Existing `provides` and
`requires` fields remain optional and default empty.

## Identity And Stewardship

An exact package identity is:

```text
(declared_steward_plugin_id, contract_id)
```

The host derives the steward id from the declaring manifest. A package cannot
self-author another steward. Contract, profile, request-schema, and response-
schema ids are bounded lowercase dotted identifiers with explicit positive
`vN` suffixes and the required capability or role prefix.

The package digest commits to normalized package content and the steward id.
It does not authenticate the steward, prove publisher ownership, establish
source trust, grant runtime priority, select a provider, or establish
authority. The same contract id under different stewards denotes different
visible packages. Duplicate source manifests for one steward remain source
conflicts; Core applies no hidden precedence.

Stewardship means responsibility for contract meaning, compatibility fixtures,
deprecation guidance, and version evolution. It is not exclusive provision.

## Compatibility Is A Claim, Not Conformance

A provided-capability reference means only that one plugin release declares an
exact package within the compatibility surface of providers it may contribute
for that capability. It does not identify which runtime provider uses the
package and is not conformance evidence.

A required-capability contract requirement means only that one plugin release
declares exact packages acceptable for a required capability. It does not
select or bind a provider.

Reference resolution proves only that a source declaration points to
available, internally consistent package data. It does not prove executable
behavior, runtime artifact identity, trust, activation, authority, or
selection. A security-sensitive operation must evaluate one exact trusted
identity in its own scope; it cannot gate on a global catalog-validity boolean.

Risk remains on the provided capability declaration and active provider
descriptor. A contract package or reference cannot lower effective risk.

## Semantic Profile, Schemas, And Digests

Each package contains bounded, non-executable UTF-8 Markdown as its semantic
profile. The host does not interpret it as code, but its exact bytes
participate in a domain-separated digest. Changing authority, effects, side
effects, errors, lifecycle, cardinality, provenance, cancellation, or other
normative semantics changes the package digest and normally requires a new
versioned identity.

Request and response schemas use
`branespace.closed_json_schema.v1`, a closed host-owned subset with no
references, composition, regex, defaults, coercion, floating schema values,
network access, or plugin callbacks. Instance validation is explicitly
budgeted.

`branespace.canonical_json.v1` defines implementation-independent bytes,
including Unicode-scalar validation, no Unicode normalization, deterministic
object-key ordering and escaping, signed 64-bit minimal integer spelling, and
exact UTF-8 emission. Ordinary serializer output is not a contract digest.

## Bounded Source Handling

Every `plugin.json` has a 262,144-byte maximum. Discovery performs one bounded
`maximum + 1` binary read before decoding or parsing. It rejects symlinks,
non-regular files, detected replacement or in-place mutation, malformed UTF-8,
oversized numeric tokens, and unsupported scalar values. Where available,
reads use no-follow and nonblocking descriptor flags and verify the same file
fingerprint before and after the read.

Package and reference sections also have companion-defined count, byte,
identifier, schema-node, depth, property, enum, and validation-work limits.
These limits apply to direct mapping validation as well as file loading. Source
inspection rejects an over-budget projection rather than silently truncating
its semantic result.

## Catalog And Inspection

The source catalog exposes bounded package identities, component and package
digests, source provenance, compatibility references, deterministic resolution
failure codes, available-package identity, and structural/reference summary
booleans. Semantic-profile and schema bodies are not returned by list
inspection.

Summary booleans are diagnostics only. One unrelated invalid plugin cannot
deny a valid operation, and one globally clean catalog cannot replace an exact
operation-scoped trust, compatibility, policy, and authority check.

## Activation And Release Replacement

Non-empty package, compatibility-reference, and contract-requirement data
participates in the activation manifest digest. Changing it makes an existing
activation stale and requires the ordinary release, enablement, activation,
reauthorization where applicable, and process-restart sequence. A mounted
process keeps one runtime generation; this ADR adds no hot reload.

ADR-008 release installation therefore permits an explicit changed release
identity at the same source path. Replacement atomically records the new
durable release metadata, resets state to `installed`, and appends
`kernel.plugin.release.replaced`. Exact release reinstall remains idempotent;
replacement preserves neither enablement nor activation.

## Accepted Package Stewardship

`ai.branespace.core.models` stewards the first accepted package:

```text
contract id: model.infer.v1
request schema: model.infer.request.v1
response schema: model.infer.response.v1
package digest: sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391
```

Its inert manifest does not claim `provides: model.infer`. Concrete model
provider plugins declare provision and pin the exact package reference. The
accepted model contract rejects lone UTF-16 surrogate code points so every
contract string is a Unicode scalar sequence compatible with canonical UTF-8.

The inert `ai.branespace.core.agent_runtime` manifest likewise does not claim
`provides: agent.run`. ADR-116's proof profile has distinct provider-result and
public-response membranes. At this decision's acceptance, general dynamic
profile semantics remained unaccepted. ADR-123 later accepts one exact dynamic
profile but neither invents nor publishes its `agent.run` package from source
stewardship alone.

## Runtime Relationship

ADR-118 supplies the exact runtime sidecar that a provider may declare for one
of its source compatibility references. Source references remain an upper
bound on runtime claims. Neither a source reference nor a sidecar proves
semantic conformance or authorizes routing, binding, permission, or
invocation.

A future consumer/provider enforcement decision must intersect the exact
consumer requirement, provider source compatibility reference, runtime
sidecar, active generation, source trust, policy, and authority in one
operation scope.

## Non-Goals

This ADR does not add contract negotiation, ranges, aliases, provider
precedence, runtime selection, permission changes, semantic-conformance proof,
signatures, marketplace trust, memory or computer-resource implementations,
agent role plans, durable tables, events, branes, relations, migrations, or
deprecation state.

## Consequences

Independent plugins can name exact capability meaning without treating source
metadata as executable truth. Semantic drift changes identity, source parsing
is bounded and race-aware, and release rollover is explicit. The deliberate
cost is that compatibility remains one input to later operation-scoped
binding; it does not become global conformance or authority by convenience.
