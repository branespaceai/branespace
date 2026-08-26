# ADR-141: Plugin-Authorable Construction Contract And Local Envelope Boundary

Date: 2026-08-25

## Status

Accepted

Accepted on 2026-08-25 after owner architecture review.

Amended in place on 2026-08-25 to admit one dedicated trusted local CLI
projection with fixed `local.cli` origin and `local.node.operator` actor. The
existing one-use local-return sink remains the construction sink; canonical
stdout is only a post-operation projection of its closed result. No HTTP,
trusted-Shell, Web Shell, or backend-plugin initiation is admitted.

Amends: ADR-034, ADR-040, ADR-124

Builds on ADR-004, ADR-016, ADR-023, ADR-064, ADR-097, ADR-117, ADR-118, and ADR-125.

Acceptance admits the generic contract-authoring and trusted local-envelope
operation below. It does not make an operator, remote source, or effectful sink
production-eligible; release qualification remains separate.

## Context

ADR-124 deliberately made its evaluator payload-blind but deferred a generic
plugin-authorable subject and operator contract. ADR-125 proved the construction
flow with one Core-stewarded public-text family. Its exact identities are
operation-specific and cannot honestly represent structured records, geometry,
documents, media, or future application-owned subjects.

Plugins need one visible way to say that a provider is a construction operator,
without a plugin-wide Boolean, a domain-specific kernel vocabulary, or an
untyped `Any`/message hook. The host must still decide which exact subject may
enter construction, which providers receive it, their order, the final gate,
and the only destination allowed to consume a release.

The admission gate is met. Independent structured-record and geometry subjects
need the same secure marker and custody while requiring materially different
schemas. Reserving one construction-only capability is also a security
invariant: per-subject generic capability names or an unenforced convenience
helper would let generic invocation and trace paths drift into content reveal.
The choice changes a public capability identity, plugin runtime registration,
generic-invocation authority, and ADR-124's authoring boundary.

## Decision

Branespace admits one domain-agnostic V1 construction capability and one
host-owned local canonical-envelope operation over ADR-124's existing flow.

### Exact Operator Marker

The reserved capability name is:

```text
construction.transform
```

It is an ordinary ADR-064 provided capability at fixed `high` risk, but it is
construction-only. A conforming provider must:

1. declare `construction.transform` exactly once in manifest
   `capabilities.provides`, at `high` risk, with at least one exact ADR-117
   contract reference;
2. register through
   `RuntimeRegistrationContext.provide_construction_operator(provider_id=...,
   steward_plugin_id=..., contract_id=..., contract_digest=..., handler=...)`;
3. thereby publish exactly one ADR-118 sidecar naming the one contract package
   that provider id implements; and
4. use one exact synchronous, contextless handler from one frozen JSON-object
   mapping to one JSON-object mapping.

The typed registration method is the runtime role marker. Generic
`provide_capability(..., capability_name="construction.transform", ...)` is
rejected. After validating every input, the typed method atomically creates the
existing provider descriptor, handler reference, and provider-contract claim;
it creates no second provider registry, grant, or selection source. A separate
later `declare_provider_contract()` call is neither required nor accepted for
that construction provider.
Atomic runtime contribution publication rejects a construction provider without
one exact handler, fixed risk, declared runtime artifacts, and exactly one
resolved matching sidecar. A plugin may support several subject packages by
registering distinct provider ids. This V1 restriction is necessary because the
contextless handler receives payload only, not a selected-contract discriminator.
No private Core envelope type crosses the plugin SDK boundary; contract identity,
authority, and custody remain host-owned outside the mapping.

A plugin that contributes only a frontend app declares none of this. A mixed
plugin may contribute app surfaces and one or more construction operators; the
operator registrations, not the plugin as a whole, are construction-specific.

### Plugin-Authored Subject Contract

Every V1 subject family is one exact ADR-117 package whose capability name is
`construction.transform`. Stewardship is open to any plugin id admitted by the
ordinary source and lifecycle rules. Core reserves no CRM, text, geometry,
document, media, event, or application vocabulary.

The package remains namespaced, versioned, schema-described, semantically
documented, canonical-JSON digest-bound, and referenced exactly. V1 eligibility
adds only these mechanical restrictions:

- request and response schema roots are closed JSON objects;
- their schema ids remain distinct as ADR-117 requires; and
- their normalized schema documents are exactly equal.

The equality makes the transform endomorphic without inventing a new schema
language or manifest field. The exact package identity serves as both the
construction subject contract and transform protocol. Schema equality never
implies compatibility with another source capability; V1 admits no automatic
capability-result adaptation.

### Atomic Local Envelope Operation

The first generic operation accepts, as one host command whose whole canonical
envelope is at most 1,048,576 bytes:

- one exact contract reference (`steward_plugin_id`, `contract_id`, and
  `contract_digest`);
- one bounded JSON-object candidate governed by that package; and
- one explicit ordered tuple of zero through thirty-two exact provider ids.

The tuple preserves repeated provider ids as distinct ordinals. Core neither
deduplicates the requested history nor infers an order from activation,
discovery, provider identity, or manifest order.

The protected subject envelope is the closed value:

```json
{
  "schema_id": "construction.subject_envelope.v1",
  "schema_version": 1,
  "subject_contract": {
    "steward_plugin_id": "example.subject_steward",
    "contract_id": "construction.transform.example_subject.v1",
    "contract_digest": "sha256:..."
  },
  "contract_schema_id": "construction.transform.request.example_subject.v1",
  "payload": {}
}
```

The example names carry no kernel meaning. X0 uses the package request-schema
id; every operator result and released subject uses its response-schema id.
Core alone may change that protected role field. Operators receive and return
only `payload`.

The command, selection, and candidate are one operation input. Before X0, the
host freshly verifies the source package and staged artifact bytes, joins them
to the exact immutable mounted-runtime snapshot, resolves every selected provider,
and seals the ADR-124 plan. Immediate reveal and release revalidation rejoins the
retained mounted generation, route, sidecar, handler, authority, and plan without
rediscovering or hashing mutable source or stage files. Post-admission filesystem
drift cannot alter pinned execution and is rejected by the next operation or remount.
There is no reusable prepared-plan handle. A host-only one-use authority is
committed to the exact package, port, provider/artifact/sidecar identity at every
ordinal, order, gate, and local destination. An ordinary ADR-010 grant for
`construction.transform` is never reveal authority and cannot substitute for that commitment.

The generic operation uses these host-owned mechanism identities:

```text
subject envelope  construction.subject_envelope.v1
operation request construction.exact_subject_request.v1
operation result  construction.exact_subject_result.v1
command           kernel.construction_flows.construct_exact_subject
profile           construction.exact_subject.explicit.v1
source adapter    construction.exact_subject.canonical_envelope_source.v1
port              construction.exact_subject.before_local_disclosure.v1
host authority    construction.exact_subject.host_authority.v1
final gate        construction.exact_subject.local_disclosure_gate.v1
sink contract     construction.exact_subject.local_disclosure.v1
sink adapter      construction.exact_subject.local_return_sink.v1
```

These roles describe one local operation; they do not privilege a payload
domain. The selected ADR-117 package supplies the subject and transform
identity. The source canonicalizes and validates the exact request-schema
instance, every stage is invoked once in the sealed order, and the final value
is validated against the identical response schema. Canonicalization uses
the exact `branespace.canonical_json.v1` encoder over the closed subject
envelope after schema validation; object insertion order is immaterial, while
floats and integers outside the signed-64 canonical range are rejected even if
an otherwise-valid ADR-117 schema would accept the integer. Binary objects,
floating-point mesh coordinates, or large document/media bytes must be
represented by bounded metadata or content references. Operators gain no
authority to dereference those references in V1.

This is an operation-eligibility limit, not a false schema mismatch. An
otherwise schema-valid source value that cannot be canonically encoded is
rejected before X0; the same defect in an operator return makes that stage
invalid and withholds the flow without fallback or sink dispatch.

The mandatory host gate revalidates package, runtime, authority, schema, and
destination custody. Only `allow` creates a destination-bound release. The
local sink atomically claims that release once and returns a fresh immutable
`construction.exact_subject_result.v1`. Only its `released` disposition contains
the final `construction.subject_envelope.v1`, with the exact contract reference,
response schema id, and final JSON value. Withheld, failed, unknown, or
inapplicable results contain no candidate and only bounded content-free reason
metadata. Denial, drift, invalidity, failure, uncertainty, or a second claim
cannot release raw X0 or a last-good generation.

The local return is not an external effect, publication, durable fact, event,
brane, or replay record. A later effectful or durable sink needs its own exact
accepted contract, authority, one-use commitment, and outcome semantics.

### Dedicated Trusted Local CLI Projection

The old rule deferred every trusted surface and left exact host policy versus a
reviewed allowlist open. The new bounded rule admits one CLI command only
because a fixed local direct operator now supplies the required host authority.
It admits `local.cli` and derives non-overridable `local.node.operator` before
any command-caused source discovery, runtime loading, lifecycle callback, or
provider work. Both are committed into and revalidated with the one-use
authority and destination; neither value is accepted from the request envelope.

Bounded standard input carries one closed request naming only the exact subject
contract, payload, and ordered provider tuple. Canonical stdout projects a
closed local-return result only after clean mounted-runtime shutdown and clean
quarantine restoration; stdout is not the construction sink and has no
authority. Shutdown or quarantine-restoration failure suppresses projection but
cannot alter the already closed construction disposition. A failed or short
standard-output write changes only the CLI process outcome and cannot retry or
alter that disposition. Diagnostics are fixed and content-free.

This same-user `containment=none` slice admits no persistent operator allowlist
or ambient membership. Its fixed command, actor, exact tuple, runtime evidence,
gate, and one-use commitment are the complete V1 admission. Any unattended,
remote, marketplace, HTTP, Shell, or plugin-initiated path requires new
architecture and authority.

### Authority And Generic-Invocation Exclusion

Installation, enablement, activation, source order, registration, contract
stewardship, sole availability, and catalog order never select an operator.
Only the host-supplied exact provider tuple participates, and every selected
stage is required. V1 has no ambient membership, saved profile, optional stage,
fallback, substitution, or automatic retry.

`construction.transform` is rejected before routing, permission lookup,
provider work, or trace construction by every generic CLI and HTTP capability
invocation path. It is callable only through ADR-124's dedicated exact-provider
construction path. A plugin receives the current bounded subject only; it
receives no context, source object, neighbor, registry, service locator,
authority, sink, callback, or generic invoker.

The host derives local-same-process execution, no mediated nested-effect
authority, `containment=none`, the final gate, and local-return destination.
Same-user plugin code retains ambient operating-system powers outside the
conforming path; this decision does not claim sandboxing or that an operator is
effect-free, safe, or semantically correct. The admitted CLI's exact command
policy is its host policy; a separately reviewed operator remains a release
qualification concern, not a persistent selection or authority source.

### Existing Specialized Flow And Future Sources

ADR-125 remains byte- and identity-exact. Its
`agent.run.sequential.response.transform` providers, contracts, consent,
durable HTTP release custody, and v2 disclosures are neither migrated nor
aliased to `construction.transform`.

V1 does not intercept a generic capability response or a durable event. A
future producer adapter must explicitly bind its source contract, supported
construction port, subject mapping, disclosure phase, and sink. Durable
post-commit event fan-out remains observation of canonical truth and is never
reinterpreted as pre-disclosure transformation.

### Ownership

- `kernel/domain` owns only the reserved capability identity, fixed risk, and the existing payload-blind ADR-124 grammar.
- plugin manifests and ADR-117 packages own subject schemas and semantics.
- plugin runtime registration owns the typed construction-provider marker and handler-shape validation.
- application services own package/provider resolution, canonical payload custody, exact plan assembly, runtime fencing, gate, and one-use local sink.
- the dedicated trusted local CLI owns only bounded input and closed-result projection; it does not own the construction sink or authority semantics.

## Alternatives Considered

- **One plugin-wide `uses_los` flag.** Rejected because mixed plugins may expose unrelated apps and multiple providers; authority belongs to each exact contribution.
- **Treat `provide_construction_operator` as unchecked sugar.** Rejected because generic registration could bypass the construction-only handler and risk rules.
- **Use per-domain capabilities or a raw `Any`/WM_USER message.** Rejected because the former bakes domains into Core and the latter loses schema, digest, selection, and reveal control.
- **Automatically transform generic capability responses.** Deferred because an honest source-to-subject/port/phase join needs additional exact source contracts and custody.
- **Add a new manifest family or schema language.** Rejected because ADR-117 packages, references, and ADR-118 sidecars already carry the necessary exact static and runtime evidence.

## Non-Goals

This decision does not admit backend-plugin initiation, HTTP or Shell exposure, remote operators, arbitrary sinks,
event interception, post-commit fan-out, effects, streaming, type-changing operators, configuration, optional stages,
open membership, saved profiles, retry, fallback, resume, durable generation content, hostile-plugin containment,
marketplace trust, or semantic-correctness proof.

## Consequences

Plugin authors gain a visible XSI-like operator role without making the kernel aware of their subjects. Frontend-only
and mixed plugins remain easy to distinguish, while one package/sidecar mechanism carries every new family.

The cost is deliberate host custody: callers must submit one exact canonical envelope and explicit order, and richer
producer or sink integration still requires an exact adapter. That narrowness prevents a generic construction feature
from becoming ambient cross-plugin messaging or a bypass around capability authority.
