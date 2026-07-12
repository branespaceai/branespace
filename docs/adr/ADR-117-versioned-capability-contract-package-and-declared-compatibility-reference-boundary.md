# ADR-117: Versioned Capability Contract Package And Declared Compatibility Reference Boundary

Date: 2026-07-11

## Status

Accepted

Accepted on 2026-07-11.

Amends: ADR-008, ADR-064, ADR-073, ADR-116

Normative companion: docs/superpowers/specs/2026-07-11-capability-contract-package-and-declared-compatibility-reference-boundary.md

Acceptance evidence: the final Core suite passed all 2,176 tests after the
security and architecture closure reviews; Ruff lint and formatting checks
passed; `git diff --check` passed; and independent reproductions found no
remaining actionable findings. The fixed `model.infer.v1` package digest is
`sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391`.

This ADR extends ADR-016, ADR-063, ADR-072, ADR-097, and ADR-115. The
amendments cover durable release replacement; narrow capability-contract
versioning; the source-only
`core.models` stewardship representation; ADR-073's conceptual `temperature`
field and malformed lone-surrogate acceptance; and removal of the inert
`core.agent_runtime` source-provision claim. It does not authorize new provider
routing, permission, binding, or successful invocation behavior.

Extended by ADR-118: a runtime provider may now declare an exact source package
reference as a host-enriched sidecar keyed by provider id, activated manifest
digest, and host-derived runtime artifact revision. Source references remain
inert, and sidecar presence still does not authorize routing or binding.

## Context

branespace has stable capability-family names such as:

```text
model.infer
agent.run
```

A source manifest can declare that a plugin provides or requires one of those
names. That is sufficient for the current active-provider registry, but it
cannot identify the exact request, response, and semantic contract expected by
independently released plugins. Plugin package SemVer cannot fill that role:
plugin releases and capability contracts evolve independently.

The first design attempt called a source declaration "provider conformance."
That was incorrect. A source manifest identifies a plugin and capability, not
an exact runtime `provider_id` or runtime artifact revision. A plugin may
register multiple providers for the same capability. A source declaration can
therefore express only a plugin-capability compatibility claim or requirement.
Provider-specific runtime/package identity requires a later atomic runtime
sidecar keyed by provider identity and runtime revision. ADR-118 later accepts
that identity fact without treating it as semantic conformance proof.

The contract package must also bind more than payload shape. Authority,
effects, side effects, error behavior, lifecycle, cardinality, provenance, and
cancellation can be contract semantics even when they are not expressible as
JSON schemas. A digest over request and response schemas alone would allow
those semantics to drift under an unchanged package digest.

## Decision

branespace adds three inert, inspectable source-manifest concepts:

1. a **versioned capability contract package**, declared by its steward;
2. a **provided-capability compatibility reference**, declared by a plugin for
   one capability it provides; and
3. a **required-capability contract requirement**, declared by a plugin for
   one capability it requires.

The package commits to:

- a declared steward plugin id;
- an unversioned capability-family name;
- a versioned contract id;
- a versioned, bounded semantic-profile document;
- a versioned request schema; and
- a versioned response schema.

The exact manifest grammar, schema language, canonical byte protocol, digest
envelopes, limits, catalog records, and failure codes are fixed by the sole
normative companion declared in `Status`.

The source shape is conceptually:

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

All new sections are optional. Existing manifests below the newly accepted
source-size ceiling retain their prior parsed meaning and manifest-digest
representation when they omit these sections.

Within `capabilities`, the pre-existing `provides` and `requires` fields also
retain their prior optional-presence, default-empty behavior. ADR-117 does not
turn their physical presence into a new compatibility requirement.

## Identity And Stewardship

An exact package identity is:

```text
(declared_steward_plugin_id, contract_id)
```

The steward id is derived from the declaring manifest. The package cannot
self-author another steward. Contract, semantic-profile, request-schema, and
response-schema ids are bounded lowercase dotted identifiers with explicit
positive `vN` suffixes and capability/role prefixes.

The digest commits to normalized package content and a declared steward
identifier. It does not authenticate the steward, establish source trust, or
prove ownership. Source provenance and source conflicts remain separately
visible. No security-sensitive consumer may trust stewardship until a future
installed-provenance or trust policy accepts the exact source.

Stewardship is responsibility for meaning, compatibility fixtures,
deprecation guidance, and version evolution. It grants no runtime priority,
exclusive implementation right, authority, or provider selection.

The same contract id under different stewards denotes distinct visible
packages. The host applies no hidden precedence. Duplicate source manifests
for one steward remain ordinary source conflicts and are excluded before
contract catalog construction.

## Compatibility References, Not Conformance

A provided-capability reference means only:

> This plugin release declares this exact package as part of the allowed
> compatibility surface for providers it may contribute under this capability.

It does not identify which runtime provider uses the package. It is an upper
bound for a future provider-specific runtime declaration, not provider
conformance evidence.

A required-capability contract requirement means only:

> This plugin release declares these exact packages acceptable for this
> required capability.

It does not select or bind a provider. Future binding must intersect the
consumer requirement, the provider plugin's declared compatibility surface,
an exact runtime provider sidecar, policy, and active source provenance.

Reference resolution proves only that source declarations point to available,
internally consistent exact package data. It does not prove implementation
correctness, runtime artifact identity, trust, activation, authority, or
selection.

## Risk Ownership

The package does not declare effective risk. In this slice, risk remains on
the provided capability declaration and the active provider descriptor under
the existing permission and registry decisions.

This avoids conflating payload/semantic compatibility with deployment-specific
operational risk and avoids making an untrusted steward package a risk
downgrade path. A later enforcement ADR may establish a kernel-approved
contract risk floor, but caller or provider input must never lower effective
risk.

## Semantic Profile

Each package contains a versioned semantic profile as bounded UTF-8 Markdown.
The host treats it as non-executable contract text. It does not parse the
document into behavior, but its exact bytes are included in a domain-separated
semantic-profile digest and therefore in the package digest.

Changing effects, side effects, errors, authority, lifecycle, cardinality,
provenance, cancellation, or other normative semantics changes the package
digest and normally requires a new versioned identity. The profile cannot
create behavior or authority by itself.

## Schema Language And Canonical Bytes

Request and response schemas use the host-owned
`branespace.closed_json_schema.v1` language. It is a small closed subset with
no references, composition, regex, defaults, coercion, floating schema values,
network access, or plugin callbacks.

Digests do not rely on an implementation's ordinary JSON serializer. ADR-117
defines `branespace.canonical_json.v1`, including Unicode-scalar validation,
no normalization, object-key ordering, control-character escaping, signed
64-bit minimal integer spelling, and exact UTF-8 emission. Golden
canonical-byte and digest vectors are normative acceptance evidence.

## Source Limits And Compatibility Consequence

ADR-117 deliberately adds a 262,144-byte maximum for every `plugin.json`.
The loader performs one bounded `maximum + 1` binary read before UTF-8 decode
or JSON parse. It stats without following symlinks, requires a regular file,
opens with no-follow and nonblocking flags where available, and requires the
opened descriptor to have the same device, inode, mode, size, modification
time, and change time observed before the open. It repeats that descriptor
fingerprint after the bounded read and rejects any in-place or replacement
mutation before content parsing. FIFOs, devices, directories, symlinks, and
detected concurrent mutation fail closed. Manifests above the limit were
previously accepted in principle and now fail source discovery. This is an
intentional manifest-contract hardening amendment, not strict backward
compatibility.

New package and reference sections also have count, aggregate-byte, identifier,
schema-node, depth, property, and enum limits that apply to direct mapping
validation as well as file loading.

File-loaded JSON numeric tokens are capped at 128 ASCII characters before
integer or floating conversion. Instance validation requires an explicit
finite work budget and distinguishes budget exhaustion from schema mismatch.
The source inspection operation rejects, rather than truncates, a projection
that would exceed its fixed record budget.

## Catalog And Inspection

The source catalog exposes:

- package identities and derived semantic/schema/package digests;
- source root and manifest path for each declaration;
- provided and required compatibility references;
- one coarse resolved/unresolved fact plus every applicable sorted failure
  code for each reference;
- available package digest when the exact identity exists;
- semantic-profile and schema component-identity conflict diagnostics;
- `structurally_valid`, meaning no catalog structural diagnostics; and
- `all_references_resolved`, meaning every listed reference has no failure
  codes.

Those booleans are inspection summaries only. No future security consumer may
gate globally on them because one unrelated plugin's invalid reference must
not deny another operation. A future consumer must select one exact trusted
identity and fail closed on missing, conflicting, untrusted, or unresolved
data in that operation's own scope.

Schema and semantic-profile bodies are not returned by the list endpoint.
Their bounded ids and digests are returned. A future bounded detail endpoint
may expose bodies if a real consumer requires it.

## Activation And Upgrade Consequence

Non-empty package, compatibility-reference, and contract-requirement data is
included in the existing activation manifest digest. Excluding it would let an
activated plugin change its declared compatibility surface without becoming
stale.

Therefore adding or changing these fields intentionally makes an existing
activation stale. Repo-local manifests changed by this proof receive a plugin
version increment and must follow the normal install, enable, activate, and,
where exact authority binds the old manifest digest, reauthorization path.
No automatic migration or silent reactivation is added.

A running server retains the runtime snapshot mounted at process composition,
and both HTTP preflight and invocation use that same generation. This slice
adds no hot reload. A changed executable plugin release therefore cannot serve
through an already running process: operators must complete the explicit
lifecycle and authority rollover, then start or restart the server so it mounts
the newly activated release. The old in-memory snapshot is never treated as
refreshed merely because durable lifecycle rows changed.

ADR-008's install path is amended so that a changed release identity can
actually complete that sequence. It atomically replaces durable release
metadata, resets state to `installed`, and appends
`kernel.plugin.release.replaced`; exact release reinstalls remain idempotent.
Replacement preserves neither enablement nor activation.

This operational rollover does not add invocation semantics, but it is not
described as behaviorally inert.

## Stewardship Migration

`ai.branespace.core.models` becomes the first explicit package steward. Its
obsolete source-only `provides: model.infer` declaration is removed. The
manifest declares `model.infer.v1` under `capabilities.contracts`, while real
provider plugins continue to declare `provides: model.infer` and pin the exact
package digest.

This corrects the prior source-catalog conflation between stewardship and
concrete provision. It changes source capability counts but does not remove an
active provider because `core.models` has no runtime entrypoint.

The same stewardship/provision correction removes the inert
`provides: agent.run` declaration from `ai.branespace.core.agent_runtime`.
ADR-117 does not invent an `agent.run` package merely to fill that space:
ADR-116 has distinct provider-handler and public response shapes, and the
general dynamic profile is not accepted. Its exact package stewardship must be
designed against the eventual provider membrane rather than inferred from an
inert manifest.

## Runtime Separation

`ActiveCapabilityProviderDescriptor` remains exactly:

```text
provider_id
provider_plugin_id
capability_name
risk_class
```

Provider-specific runtime/package identity requires a later atomically
published sidecar keyed by at least:

```text
provider_id
provider_plugin_id
capability_name
activated_manifest_digest
runtime_artifact_revision
contract_digest
```

That sidecar, runtime artifact hashing, activation enforcement, and provider
binding are not accepted here.

## First Proof

`ai.branespace.core.models` stewards `model.infer.v1`, including the exact
accepted `model.infer.request.v1` and `model.infer.response.v1` structural
semantics plus a normative semantic profile.

Repo-local OpenAI and Ollama plugin releases pin that package as
plugin-capability compatibility references. Differential tests compare the
closed schemas with the existing model request/response validators, including
every closed field/type/cardinality mutation, all provider-trace fields, the
fixed unpadded whitespace set, Unicode scalar boundaries, and operation-budget
boundaries. This is a package and reference proof, not runtime-provider
conformance evidence.

The proof corrects one malformed edge in the existing Python validator: lone
UTF-16 surrogate code points were accidentally accepted as strings even though
they are not Unicode scalar values and cannot participate in the canonical
UTF-8 contract. Request text, response text, model identity, and provider-trace
identity now reject U+D800 through U+DFFF before provider work. No previously
successful Unicode-scalar request or response changes meaning.

The external agentic-engine plugin may adopt a provided-capability reference
for its composite `model.infer` surface and a required-capability contract
requirement for its downstream `model.infer` dependency in a later independently
verified revision. Core does not edit that external repository in this phase.

## Explicit Non-Goals

Except for the explicit malformed-Unicode and plugin-release-replacement
corrections above, ADR-117 does not add or change:

- runtime provider activation, registration, routing, selection, or invocation;
- permission decisions, authority scopes, or effective risk;
- provider-specific conformance or runtime sidecars;
- runtime code hashing, signatures, attestations, or marketplace trust;
- provider or consumer version negotiation, ranges, wildcards, or aliases;
- memory, computer-resource, tool, channel, model, or agent implementations;
- agent role plans, budgets, continuation, termination, Jobs, Runs, or Moves;
- durable tables, events, branes, relations, or migrations; or
- deprecation state.

## Acceptance Gate

ADR-117 moved to Accepted after one Core revision proved:

1. strict parsing and deep immutability for every new declaration;
2. intentional bounded manifest reads and all direct-mapping resource limits;
3. a closed deterministic schema language and budgeted instance validator;
4. implementation-independent canonical bytes with fixed golden vectors;
5. semantic-profile, request-schema, response-schema, and package digests;
6. source provenance, structural diagnostics, and all reference failure codes;
7. source HTTP inspection with deterministic ordering and no schema/profile bodies;
8. manifest activation digest coverage and explicit stale-activation tests;
9. unchanged four-field runtime provider descriptor and unchanged successful
   invocation behavior outside the explicit lone-surrogate correction;
10. `core.models` stewardship migration and versioned OpenAI/Ollama references;
11. differential `model.infer.v1` schema parity tests; and
12. focused and complete tests, lint, formatting, and architecture checks passing.
