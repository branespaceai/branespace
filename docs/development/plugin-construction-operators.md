# Plugin-authored construction operators

This document describes the Accepted [ADR-004](../adr/decisions/governance/ADR-004-principals-policy-construction-and-scoped-authority.md) contract for plugin-authored
construction history, also called the Linear Operators Stack (LOS), and its
dedicated trusted local CLI. Architecture acceptance does not by itself qualify
an individual operator plugin or a release bundle for production.

The design borrows the useful part of an XSI-style operator stack: an operator
transforms the current value of a subject without needing to know where that
subject came from or where an approved result will go. Branespace deliberately
does not define a universal CRM, text, document, media, geometry, or application
payload. Each subject family remains an exact plugin-stewarded contract.

## How a construction operator is identified

There is no root-level `uses_los` flag and no separate operator registry. A
plugin opts into the role in two mutually reinforcing places:

1. Its manifest provides the exact high-risk capability
   `construction.transform` and references at least one exact ADR-002 contract
   package.
2. Its Python runtime registers each operator with the typed
   `context.provide_construction_operator(...)` method.

The typed call is the immediately visible code-level marker. It atomically
stages one provider descriptor, one synchronous handler, and one exact contract
claim. During host materialization and publication, that claim is joined with
the activated runtime evidence and becomes the provider-contract sidecar. The
generic `provide_capability(...)` method cannot register
`construction.transform`, and a construction operator cannot attach a second
contract later with `declare_provider_contract(...)`.

A frontend-only plugin declares neither marker. A mixed plugin may expose a web
entrypoint and independently register one or more construction operators. App
surfaces do not become operators merely because they share a plugin package.

The complete isolated examples are:

- `tests/fixtures/construction_operator_catalog/app.structured_publication` — a
  mixed web app and structured-record operator;
- `tests/fixtures/construction_operator_catalog/provider.external_metadata_stamp`
  — an independent plugin that joins the structured-record family stewarded by
  the mixed app; and
- `tests/fixtures/construction_operator_catalog/provider.integer_geometry` — an
  integer-geometry operator with a materially different subject schema.

Those subjects are deliberately unrelated examples. Their names and fields
carry no meaning in Core. They are repository test fixtures, not bundled or
production-qualified operator plugins.

## Declare the exact subject contract

An operator references one namespaced, versioned, schema-described, digest-bound
ADR-002 package for `construction.transform`. The plugin may steward its own
package or reference a package stewarded by another plugin. V1 requires:

- closed JSON-object request and response schema roots;
- distinct request and response schema IDs;
- exactly equal normalized request and response schema documents; and
- a semantic profile that describes the subject and transform without granting
  authority.

The equal schema bodies make the transform endomorphic: every stage consumes
and produces the same subject family. Distinct schema IDs still protect the
input and output roles. A schema declaration or matching digest is compatibility
evidence, not installation, activation, selection, payload access, or release
authority.

The providing manifest entry has this shape:

```json
{
  "name": "construction.transform",
  "risk_class": "high",
  "contract_references": [
    {
      "steward_plugin_id": "example.subjects",
      "contract_id": "construction.transform.example_subject.v1",
      "contract_digest": "sha256:<exact normalized package digest>"
    }
  ]
}
```

See the example manifests above for complete contract packages. Changing the
schema, semantics, authority, failure behavior, custody, or effect expectations
normally requires a new package version and digest.

## Register and implement the operator

The runtime registration is keyword-only:

```python
def transform(payload):
    return {
        "schema_version": payload["schema_version"],
        "value": payload["value"],
    }


def register(context) -> None:
    context.provide_construction_operator(
        provider_id="example.operators.normalize",
        steward_plugin_id="example.subjects",
        contract_id="construction.transform.example_subject.v1",
        contract_digest="sha256:<exact normalized package digest>",
        handler=transform,
    )
```

The handler contract is intentionally small:

- one exact synchronous Python function;
- exactly one positional argument and no defaults, variadic parameters,
  keyword-only parameters, synthesized signature, coroutine, or generator;
- input is a deeply frozen plain `Mapping`, not a private Core envelope;
- output is a JSON-object mapping valid under the package response schema;
  and
- no context object, invoker, selected-contract discriminator, sink, store,
  secret, callback, or nested-effect authority is supplied.

Register a distinct provider ID for every contract or version. One provider
identity has exactly one handler and one contract sidecar. The host may place
the same provider ID at multiple ordinals in a construction history; each
ordinal remains a distinct sealed stage.

Several plugins may reference and implement the same stewarded subject package.
They do not import each other: the host joins each exact manifest reference,
activated runtime, sidecar, and handler to the steward package, then includes
only the explicitly ordered providers in that operation.

## What happens during construction

V1 has one host-owned, local operation. Its atomic input contains an exact
contract reference, the request-schema ID, one bounded JSON-object candidate,
and an explicit ordered tuple of zero to 32 provider IDs.

```text
raw candidate
  -> exact package and provider resolution
  -> request-schema validation
  -> canonical X0 custody envelope
  -> explicitly ordered operators, once per ordinal
  -> response-schema and canonical-value validation after every stage
  -> mandatory host disclosure gate
  -> one-use local return sink
```

Core owns the protected contract identity and changes the request role to the
response role; operators see only the payload. The host seals admission,
ordering, package and artifact identities, authority, gate, and destination.
Installation or activation never inserts an operator into ambient traffic.

Before X0, the host freshly verifies source/package evidence and staged artifact
bytes once per distinct selected provider, joining them to the exact immutable,
digest-bound mounted snapshot. Repeated ordinals reuse those retained bytes but
remain distinct stages; live generation, route, sidecar, handler, authority, and
reference identity are still checked at each reveal and release. Filesystem drift
after admission cannot change the current operation's pinned code and is rejected
by the next operation or load. This optimization does not trust new content: every
new stage output still receives full schema and canonical-value validation once.

Payloads use the closed canonical JSON subset: objects, arrays, strings,
booleans, `null`, and signed 64-bit integers. Floats and binary objects are not
native values. Large documents, media, or meshes must use bounded metadata or
content references, and V1 grants no authority to dereference those references.
The complete command is bounded to 1,048,576 bytes. Protected custody has a
small fixed allowance for the host-owned request-to-response schema-role change,
and a released result has one further fixed allowance for its wrapper. Those
allowances keep every value bounded without making an otherwise maximal eligible
command unreleasable merely because the response schema ID or disposition
metadata is longer.

The source is validated against the declared request schema before it becomes
canonical X0. A schema-valid integer outside the signed-64 range is an operation
eligibility failure, not a schema mismatch. Invalid, failed, uncertain, denied,
or drifted stages withhold the flow; no last-good value or raw X0 is released as
fallback.

## Invoke the dedicated local CLI

`construction apply` is the only admitted generic construction surface. It
reads one complete request from standard input; origin, actor, authority,
source, gate, and sink are not command fields. The host fixes the command origin
to `local.cli` and actor to `local.node.operator` before source discovery or
runtime work.

```console
branespace construction apply \
  --home /path/to/node-home \
  --plugin-source-root /path/to/plugin-catalog <<'JSON'
{
  "schema_id": "construction.exact_subject_request.v1",
  "schema_version": 1,
  "subject": {
    "schema_id": "construction.subject_envelope.v1",
    "schema_version": 1,
    "subject_contract": {
      "steward_plugin_id": "example.subjects",
      "contract_id": "construction.transform.example_subject.v1",
      "contract_digest": "sha256:<exact normalized package digest>"
    },
    "contract_schema_id": "construction.transform.request.example_subject.v1",
    "payload": {}
  },
  "operator_provider_ids": [
    "example.operators.first",
    "example.operators.second"
  ]
}
JSON
```

The raw standard-input value is limited to 1,048,576 bytes, uses strict UTF-8
and JSON, rejects duplicate or extra fields, and must contain the exact closed
request shape. Provider IDs are explicit, ordered, and may repeat. No persistent
allowlist, automatic discovery, or ambient operator membership changes that
selection.

After the one-use local-return sink reaches a closed result and the mounted
runtime shuts down cleanly, stdout receives exactly one LF-terminated canonical
`construction.exact_subject_result.v1`. Exit status is zero only for a released
result. A valid withheld, failed, unknown, or inapplicable result is still
projected canonically and exits nonzero; malformed input exits with status 2.
Diagnostics are fixed and content-free.

Stdout is a projection, not the construction sink. A short or failed stdout
write cannot retry the sink or alter an already closed construction disposition.
A runtime-shutdown or output-quarantine failure suppresses projection and exits
nonzero; it likewise cannot rewrite the construction disposition.

## Host control and trust limits

`construction.transform` is construction-only. Generic capability invocation,
generic preflight, generic HTTP invocation, and generic durable invocation
tracing reject it before payload interpretation or provider routing. An ordinary
capability grant never reveals construction payloads.

The final gate is mandatory, and only its `allow` decision can produce a
destination-bound one-use release. The initial local sink returns a fresh
immutable result and creates no event, brane, setting, projection, replay
record, or other durable fact.

The 32-stage ceiling is a safety bound, not a latency promise. Release
qualification measures the complete selected history; it does not turn the
ceiling into an automatic performance guarantee.

During the CLI-owned discovery, runtime load, lifecycle, operator, and shutdown
interval, the host replaces Python standard streams and native file descriptors
1 and 2 with non-retaining discard sinks. Plugin `print` and ordinary
`os.write(1/2, ...)` output therefore cannot precede the gate, leak a subject,
or corrupt the one-result protocol. The originals are restored only after
shutdown, before result projection.

Plugin code still runs as the current operating-system user with
`containment=none`. The narrow handler contract and host custody do not sandbox
a malicious plugin or prove that its behavior is safe or semantically correct.
Code that captured a host descriptor before quarantine, retains hostile
background work beyond runtime shutdown, or directly tampers with process state
remains outside this same-user containment claim. Do not install unreviewed
operators.

Synchronous in-process handlers also have no containment, cancellation, or
resource-budget guarantee: they can hang, allocate without bound, or otherwise
self-deny the local process. Explicit source-root/catalog mounting inherits the
platform's current lack of a global catalog-count work ceiling, so a pathological
local catalog can likewise cause trusted-operator self-denial of service. These
are broader `containment=none` availability limits, not construction-history
authority or confidentiality guarantees.

## Deliberate V1 exclusions and future extension points

V1 does not:

- intercept arbitrary agent, model, capability, application, or event payloads;
- expose a plugin-callable generic construction command or an HTTP route;
- permit arbitrary producer adapters, destinations, effectful sinks, or
  persistent construction histories;
- provide automatic discovery, ranking, ordering, or ambient participation;
- turn durable post-commit events into pre-disclosure transformations; or
- replace the specialized, byte-compatible
  `agent.run.sequential.response.transform` flow governed by [ADR-020](../adr/decisions/agents/ADR-020-profile-routing-schedules-and-response-gates.md).

Future subject producers must add an exact adapter that binds the source
contract, supported construction port, subject mapping, disclosure phase, and
sink. Effectful or durable sinks require their own authority and commitment
decisions. Durable post-commit event fan-out remains observation of canonical
truth and stays separate from LOS transformation.

The governing architecture decision is
[ADR-004](../adr/decisions/governance/ADR-004-principals-policy-construction-and-scoped-authority.md).
