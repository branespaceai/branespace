# Capability Contract Package And Declared Compatibility Reference Boundary

Date: 2026-07-11

Status: Accepted normative companion to ADR-117

Authority: This document inherits only ADR-117's Accepted status and scope.

Governing ADR: ADR-117. No other ADR incorporates this file.

Accepted on 2026-07-11 with the same 2,176-test Core gate, lint/format checks,
independent digest reproduction, and security/architecture closure evidence
recorded by ADR-117.

Amended in place with ADR-117 on 2026-07-31: the default response-schema id
prefix remains `capability_name + ".response."`; only the exact
`agent.run.provider_result.v1` identity is additionally admitted in the
response-schema role for `agent.run`. No grammar field, schema role, digest
envelope, or package has been added.

## 1. Scope

This specification fixes the first source representation of versioned
capability contracts and plugin-capability compatibility declarations.

Source discovery parses bounded data, derives digests, resolves exact
references, and reports diagnostics. It does not import, activate, route,
authorize, bind, or invoke plugin code.

## 2. Manifest Grammar

`capabilities` accepts exactly:

```text
contracts
provides
requires
contract_requirements
```

`contracts` and `contract_requirements` are optional and default to empty
lists. `provides` and `requires` retain their existing optional-presence,
default-empty behavior. Canonical manifest payloads continue to emit the two
legacy fields, preserving the pre-ADR digest shape.

### 2.1 Contract Package

Each `contracts` item contains exactly:

```text
contract_id
capability_name
semantic_profile
request_schema
response_schema
```

`semantic_profile` contains exactly:

```text
profile_id
media_type
document
```

Each request/response schema contains exactly:

```text
schema_id
schema_language
schema
```

### 2.2 Provided Compatibility Reference

Each existing `provides` item retains required `name` and `risk_class` and
accepts one optional field:

```text
contract_references
```

It defaults to an empty list. Each item contains exactly:

```text
steward_plugin_id
contract_id
contract_digest
```

### 2.3 Required Contract Requirement

Each `contract_requirements` item contains exactly:

```text
name
accepts
```

`name` must occur exactly once in `capabilities.requires`. `accepts` is a
non-empty list of exact reference objects with the same shape as
`contract_references`. At most one requirement may exist per required
capability name.

A required capability may omit a contract requirement for backward
compatibility. A future enforcement ADR must decide where an exact requirement
becomes mandatory.

### 2.4 General Parsing Rules

Unknown fields are rejected at every level. Lists reject duplicate identities.
Declaration order is retained in the manifest object and activation digest;
catalog output is sorted explicitly.

When new fields are absent or empty, `manifest_contract_payload()` omits them,
preserving the pre-ADR payload and digest representation.

## 3. Identifier Grammar And Limits

Existing plugin ids and capability names retain the lowercase dotted grammar.
New identities are additionally bounded to 255 UTF-8 bytes.

Every contract, profile, and schema id ends in `.vN`, where `N` is an integer
from 1 through 2147483647 written without leading zeroes.

Prefix rules are exact:

```text
contract_id        starts with capability_name + "."
profile_id         starts with capability_name + ".semantics."
request schema id  starts with capability_name + ".request."
response schema id starts with capability_name + ".response."
```

Request and response schema ids must differ. A package's declared steward is
the containing manifest id and is not a package field.

There is one closed exception to the response-schema prefix rule:

```text
capability_name      agent.run
schema_role          response
schema_id             agent.run.provider_result.v1
```

This exception matches by all three exact values. It does not admit another
capability, another `agent.run.provider_result.*` version, a caller-declared
role, or a second response schema. The manifest field remains
`response_schema`; the component digest uses `schema_role: response`; and
schema-conflict identity remains `(schema_id, schema_role)`. The distinct
host-synthesized public values, `agent.run.response.v1` for ADR-116 and
`agent.run.sequential.response.v1` for ADR-123, are outside the provider package
membrane.

The schema language is exactly:

```text
branespace.closed_json_schema.v1
```

The semantic media type is exactly:

```text
text/markdown;charset=utf-8
```

## 4. Resource Limits

The host enforces:

```text
maximum raw plugin.json bytes                         262144
maximum contract packages per manifest                    32
maximum contract requirements per manifest                32
maximum references in one provides/requirement item        32
maximum total new compatibility references per manifest   256
maximum semantic-profile document UTF-8 bytes           32768
maximum one schema canonical UTF-8 bytes                65536
maximum aggregate profile-plus-schema bytes per manifest 196608
maximum schema-node depth                                  16
maximum schema nodes                                      512
maximum object properties per schema node                 128
maximum required names per schema node                    128
maximum enum members per schema node                      128
maximum property-name UTF-8 bytes                         128
maximum enum-string UTF-8 bytes                          4096
maximum file-loaded JSON numeric-token ASCII bytes        128
maximum projected plugin-contract records per request    4096
canonical JSON integer range                 signed 64-bit
```

The file loader first stats without following symlinks, requires a regular
file, then opens read-only with no-follow, nonblocking, and close-on-exec flags
where the platform exposes them. It verifies that the opened descriptor is the
same regular device/inode, mode, size, modification time, and change time
observed before open, then performs one buffered read of 262145 bytes. It
repeats that descriptor fingerprint after the read. Symlinks, FIFOs, devices,
directories, replacement between stat and open, and detected same-inode or
replacement mutation during the read fail without content parsing. If more
than 262144 bytes are returned, it rejects before UTF-8 decode or JSON parse.
UTF-8 decoding is strict. Duplicate object keys, invalid JSON constants,
numeric integer or floating tokens longer than 128 ASCII characters, recursion
errors, and non-object roots fail as clean manifest errors. Numeric token
length is enforced by JSON parser callbacks before numeric conversion; it does
not depend on interpreter-wide integer-digit configuration.

Direct `PluginManifest.from_mapping()` validation enforces every new-section
count and aggregate-byte limit even though no raw file exists. It checks
bounded list lengths and schema structure before materializing, normalizing,
sorting, copying, or serializing nested content. Exported contract value
objects validate and deep-freeze direct construction; typed schema values do
not bypass the closed-language validator.

Depth counts the root schema node as 1. A schema node is each object declaring
`type`, including `items` and every property schema.

Catalog construction uses indexed linear passes plus deterministic sorting; it
must not repeatedly scan all packages for every reference.

Before constructing either catalog, the app service sums source errors, source
conflicts, existing named declarations, packages, and references. A total
above 4096 aborts immediately. It then passes the exact remaining budget to
capability-catalog construction. The catalog derives component-conflict
diagnostics and checks the remaining budget before reference construction or
final sorting. The HTTP route returns status 422 and no partial catalog. It
must not truncate records while reporting a valid or complete result.

## 5. Unicode Rules

Every string used by the new package, profile, schema, reference, and digest
protocol must contain Unicode scalar values only. Code points U+D800 through
U+DFFF are rejected. No Unicode normalization is performed or implied.

String length constraints count Unicode scalar values. Because invalid
surrogates are rejected, this is the number of code points, not UTF-8 bytes or
UTF-16 code units.

`unpadded: true` uses this fixed whitespace set at both ends:

```text
U+0009..U+000D
U+001C..U+0020
U+0085
U+00A0
U+1680
U+2000..U+200A
U+2028
U+2029
U+202F
U+205F
U+3000
```

No other code point is stripped. This set matches the accepted Core
`model.infer.v1` unpadded-string behavior at this decision revision and is
fixed by the schema-language version.

## 6. Closed Schema Language

Every schema node is an object with one string `type`. Supported types are:

```text
object array string integer boolean null
```

Floating `number` is not supported. Booleans are never integers.

### 6.1 Object

Allowed and required keys:

```text
type properties required additionalProperties
```

`properties` is an object. Property names are non-empty, unpadded Unicode
scalar strings within the byte limit. Each value is another schema node.
`required` is a unique list whose members all exist in `properties`.
`additionalProperties` is exactly `false`.

### 6.2 Array

Allowed keys:

```text
type items minItems maxItems
```

`items` is required and is one schema node. Bounds are optional integers from
0 through 10000. When both exist, `minItems <= maxItems`.

### 6.3 String

Allowed keys:

```text
type minLength maxLength const enum unpadded
```

Lengths are optional integers from 0 through 3145728 (ADR-159, 2026-10-02). When both exist,
`minLength <= maxLength`. `const` is a string. `enum` is a non-empty unique
list of strings. `const` and `enum` are mutually exclusive. `unpadded`, when
present, is exactly `true`. Fixed values must satisfy all declared constraints.

### 6.4 Integer

Allowed keys:

```text
type minimum maximum const
```

Constraint literals are signed 64-bit integers excluding booleans. Bounds are
optional and ordered. `const` must satisfy them. Instance integers are
arbitrary-precision JSON integers; the schema does not silently impose a
signed-64-bit instance ceiling absent from the accepted contract.

### 6.5 Boolean And Null

Allowed keys are `type` and optional `const`. Boolean const is a boolean. Null
const is null.

### 6.6 Rejected Features

All unknown keywords are rejected. Therefore references, ids, definitions,
composition, conditionals, regex, format, defaults, examples, descriptions,
coercion, mutation, executable validators, and network resolution are absent.

## 7. Instance Validation Semantics

The host implements this schema language even though it is not wired into
provider invocation in this slice. Every call must supply a finite immutable
validation budget containing positive maxima for:

```text
nodes visited
nesting depth
aggregate UTF-8 bytes across instance strings and object keys
array items visited
integer absolute bit length
```

The validator checks the budget before recursive work and accounts for strings
incrementally, one Unicode scalar at a time, without allocating a complete
UTF-8 encoding. It uses signed integer `bit_length()` directly and never copies
an integer through `abs()` merely to enforce a budget. Exhaustion raises a
dedicated budget-exhaustion error, not a schema-mismatch error. A value can
therefore remain contract-valid in the abstract while exceeding one
operation's finite validation budget.

Instance validation:

- accepts only JSON-compatible objects, arrays, scalar values, and null;
- rejects non-string object keys, non-scalar Unicode, floats where no supported
  type exists, and booleans for integer schemas;
- applies exact object membership and required fields;
- applies array cardinality and recursively validates each item;
- applies string scalar-count, fixed value, enumeration, and fixed unpadding;
- applies arbitrary-precision integer bounds and const;
- uses exact type-and-value equality with no coercion or normalization; and
- reports failure without mutating the instance.

This validator is a reusable kernel function but is not an activation,
permission, routing, or invocation consumer under ADR-117.

## 8. `branespace.canonical_json.v1`

The digest protocol accepts only objects with unique string keys, arrays,
Unicode-scalar strings, signed 64-bit integers from -9223372036854775808
through 9223372036854775807, booleans, and null. Floating values and integers
outside that fixed range are rejected before decimal conversion. The range is
part of the protocol and cannot vary with interpreter-wide integer settings.

Canonical bytes are emitted recursively:

1. Object member names are ordered lexicographically by Unicode scalar-value
   sequence. No normalization or locale collation occurs.
2. Objects emit `{`, members separated by `,`, name and value separated by
   `:`, and `}` with no whitespace.
3. Arrays preserve input order and emit `[`, comma-separated values, and `]`
   with no whitespace.
4. Strings emit surrounding ASCII `"`. ASCII quote and backslash emit `\"`
   and `\\`. U+0000 through U+001F emit lowercase six-byte `\u00xx` escapes.
   Every other Unicode scalar emits its shortest UTF-8 byte sequence directly,
   including U+2028 and U+2029.
5. Signed 64-bit integers emit minimal base-10 ASCII: `0`, or optional `-` plus
   digits with no leading zero.
6. Booleans and null emit `true`, `false`, and `null`.

Before digest serialization, schema documents are normalized by recursively
sorting the semantically unordered `required` and `enum` lists by Unicode
scalar-value sequence. All other arrays preserve order.

Normative golden vectors must be present in tests and this specification at
acceptance. At minimum they cover ASCII controls, quote/backslash, non-ASCII
scalars, key order, negative integers, unordered schema arrays, and surrogate
rejection. The accepted revision must contain literal canonical bytes and
literal digest values rather than values computed only inside one test.

The accepted canonical-byte vector is the object with insertion-independent
members `z = -2`, `a = "quote=\" slash=\\ line=\n e=é"`, and
`array = [true, false, null, 0]`. Its canonical UTF-8 text is exactly:

```text
{"a":"quote=\" slash=\\ line=\u000a e=é","array":[true,false,null,0],"z":-2}
```

Its UTF-8 bytes in lowercase hexadecimal are exactly:

```text
7b2261223a2271756f74653d5c2220736c6173683d5c5c206c696e653d5c753030306120653dc3a9222c226172726179223a5b747275652c66616c73652c6e756c6c2c305d2c227a223a2d327d
```

The acceptance tests also fix vectors for reordered `required` and `enum`
members, non-ASCII key ordering, quote/backslash/control escaping, floats,
cycles, and lone-surrogate rejection.

## 9. Digest Envelopes

All digests are lowercase:

```text
sha256:<64 lowercase hexadecimal characters>
```

For each envelope below, digest derivation is exactly:

```text
canonical_bytes = branespace.canonical_json.v1(envelope)
digest = "sha256:" + lowercase_hex(SHA-256(canonical_bytes))
```

`lowercase_hex` emits exactly 64 ASCII hexadecimal characters. Semantic
profile input is the decoded Unicode scalar sequence stored in the parsed
manifest, not the original `plugin.json` escape spelling. Schema input is the
validated, semantically normalized schema object described in section 8.

### 9.1 Semantic Profile

```json
{
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "branespace.capability_semantic_profile_digest.v1",
  "steward_plugin_id": "...",
  "capability_name": "...",
  "profile_id": "...",
  "media_type": "text/markdown;charset=utf-8",
  "document": "..."
}
```

### 9.2 Request Or Response Schema

```json
{
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "branespace.capability_contract_schema_digest.v1",
  "steward_plugin_id": "...",
  "capability_name": "...",
  "schema_role": "request",
  "schema_id": "...",
  "schema_language": "branespace.closed_json_schema.v1",
  "schema": {}
}
```

`schema_role` is exactly `request` or `response`.

For the exact `agent.run.provider_result.v1` exception in section 3,
`schema_role` is still exactly `response`. The schema and package digest
protocols do not gain a provider-result role or a new envelope field.

### 9.3 Package

```json
{
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "branespace.capability_contract_digest.v1",
  "steward_plugin_id": "...",
  "contract_id": "...",
  "capability_name": "...",
  "semantic_profile": {
    "profile_id": "...",
    "media_type": "text/markdown;charset=utf-8",
    "semantic_profile_digest": "sha256:..."
  },
  "request_schema": {
    "schema_id": "...",
    "schema_language": "branespace.closed_json_schema.v1",
    "schema_digest": "sha256:..."
  },
  "response_schema": {
    "schema_id": "...",
    "schema_language": "branespace.closed_json_schema.v1",
    "schema_digest": "sha256:..."
  }
}
```

The package has no self-authored digest. The host derives all four digests.
Plugin version, paths, entrypoints, source root, runtime code, provider ids,
risk, and unrelated manifest declarations are excluded.

## 10. Catalog Records And Provenance

The catalog is built from conflict-free `SourcePluginRecord` values so each
record retains `source_root` and `manifest_path`.

Package records contain:

```text
source_root manifest_path declared_steward_plugin_id
contract_id capability_name contract_digest
profile_id media_type semantic_profile_digest
request_schema_id request_schema_language request_schema_digest
response_schema_id response_schema_language response_schema_digest
```

List projections do not contain semantic or schema bodies.

Reference records contain:

```text
source_root manifest_path declaring_plugin_id
direction (provides or requires) capability_name
declared_steward_plugin_id contract_id declared_contract_digest
available_contract_digest or null
reference_resolved
failure_codes
```

`available_contract_digest` is populated whenever the exact package identity
exists, even when another check fails. `reference_resolved` is true exactly
when `failure_codes` is empty.

Structural diagnostics contain:

```text
code declared_steward_plugin_id component_role component_id
affected_contract_ids detail
```

Ordering is:

```text
packages:   declared_steward_plugin_id, contract_id, contract_digest
references: declaring_plugin_id, direction, capability_name,
            declared_steward_plugin_id, contract_id, declared_contract_digest
diagnostics: code, declared_steward_plugin_id, component_role, component_id,
             affected_contract_ids
```

## 11. Structural Diagnostics And Reference Resolution

ADR-117 catalog structural diagnostics are:

```text
capability_semantic_profile_identity_conflict
capability_schema_identity_conflict
```

The semantic-profile diagnostic occurs when one declared steward reuses one
`profile_id` with different semantic-profile digests across packages. The
schema diagnostic occurs when one declared steward reuses
`(schema_id, schema_role)` with different schema digests across packages. Each
lists every affected contract id. All package declarations remain counted and
visible.

Duplicate contract ids inside one manifest are parse errors. Duplicate
manifest ids are existing source conflicts and their records do not reach this
catalog. The catalog must not collapse or reinterpret source conflicts.

Reference failure codes are:

```text
missing_contract
semantic_profile_identity_conflict
schema_identity_conflict
contract_digest_mismatch
capability_mismatch
```

If identity is missing, `missing_contract` is the only applicable code. When
identity exists, every independently applicable remaining code is included and
the final tuple is sorted exactly as listed above. There is no single-status
precedence that hides simultaneous defects.

`structurally_valid` is true exactly when structural diagnostics are empty.
`all_references_resolved` is true exactly when every reference has an empty
failure-code tuple; it is vacuously true when there are no references. Both are
inspection summaries only.

## 12. Source Inspection Surface

The trusted read-only endpoint:

```text
GET /api/v1/plugin-contracts
```

adds:

```text
capability_contract_package_count
capability_contract_packages
capability_contract_reference_count
capability_contract_references
capability_contract_diagnostic_count
capability_contract_diagnostics
capability_contract_catalog_structurally_valid
capability_contract_all_references_resolved
```

The existing source errors and source conflicts remain separate. No detail or
mutation route is added. The activated-contract endpoint is unchanged.

## 13. Activation Digest And Rollover

`manifest_contract_payload()` includes non-empty `contracts`, non-empty
`contract_references`, and non-empty `contract_requirements` exactly as parsed.
Empty optional sections remain omitted.

Tests prove:

- pre-ADR manifest payload and digest vectors remain unchanged when new fields
  are absent;
- changing any new semantic field changes the manifest digest;
- an activation using the old digest becomes stale;
- normal reactivation accepts the new digest; and
- no unresolved reference independently blocks activation in this slice.

Every repository manifest changed by the proof increments its plugin version.
Installing that changed source release replaces the lifecycle release identity
atomically, resets state to `installed`, preserves `installed_at`, advances
`updated_at`, and appends `kernel.plugin.release.replaced`. The event contains
closed before/after snapshots of plugin id, name, version, source root,
manifest path, and state. Exact release reinstalls append no event. The user
must explicitly enable and activate the replacement.

## 14. `model.infer.v1` Proof Package

The declared steward is `ai.branespace.core.models`. Exact identities are:

```text
contract             model.infer.v1
semantic profile     model.infer.semantics.v1
request schema       model.infer.request.v1
response schema      model.infer.response.v1
```

The request schema describes exactly:

- integer `schema_version` equal to 1;
- non-empty `input` array of exact text blocks;
- each block has `type` equal to `text` and non-empty string `text`;
- optional exact `generation` with optional positive integer
  `max_output_tokens`;
- optional exact `model` with optional non-empty unpadded string
  `requested_model_id`; and
- optional exact empty `metadata`.

The response schema describes exactly:

- integer `schema_version` equal to 1;
- non-empty `output` array of exact text blocks whose text may be empty;
- optional accepted `stop_reason` enum;
- optional exact empty `usage`; and
- optional exact `provider_trace` with required non-empty unpadded
  `provider_id`, `provider_plugin_id`, `request_schema`, and `response_schema`.

The semantic profile records the accepted model-transformation effect,
closed payload behavior, provider-owned external inference side effect,
provider-trace meaning, authority separation, and absence of agent lifecycle or
loop semantics. Its complete text lives in the source manifest and is bound by
the package digest.

The independently reproduced literal digests are:

```text
semantic profile  sha256:e35a43b3169490b5a38d1834dd03a24ec7453d3eeece9cb5a8542e1875b9dc0c
request schema    sha256:0c58f9f7df27fb096118021673394e2628ecf80fdb371dd0cd25a508cec02884
response schema   sha256:2a75c16b1500d986c14e1a3b74e444f76241989e25571d389437f5c75c468d33
package           sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391
```

They were reproduced on 2026-07-11 with a standalone standard-library encoder
under `/private/tmp` that did not import or call the Branespace canonicalizer,
schema, digest, or catalog implementation. The reproduced values exactly match
the fixed tests and the OpenAI/Ollama manifest references.

## 15. Required Tests

At minimum:

1. old manifests below the limit preserve parsed meaning and digest payload;
2. the exact 262144/262145 byte boundary, strict UTF-8 failure, and regular-file
   no-follow rejection for symlinks and FIFOs plus post-read mutation rejection;
3. exact 128/129-character numeric-token parsing boundaries;
4. systematic coverage of every new missing/unknown field, plus duplicates,
   references, and count limits;
5. direct-mapping aggregate limits and deep immutability;
6. every schema node, constraint, rejected keyword, and resource limit;
7. instance-validation semantics, every budget dimension, and fixed whitespace;
8. canonical JSON golden vectors and surrogate rejection;
9. independent semantic, request, response, and package digest vectors;
10. excluded package fields do not affect package digest;
11. all structural diagnostics and simultaneous reference failure codes;
12. same contract id under different stewards remains distinct;
13. source provenance and deterministic HTTP ordering;
14. exact projection-budget acceptance/rejection with no partial response;
15. no schema/profile bodies in the HTTP list response;
16. activation staleness, release replacement, explicit re-enable/reactivation,
    rollback on event failure, and unresolved-reference inertness;
17. the activated endpoint and four-field active-provider descriptor unchanged;
18. differential model request/response acceptance against the package schemas;
19. `core.models` no longer appears as a source provider;
20. OpenAI and Ollama references equal the fixed package digest; and
21. the exact `agent.run` / `response` / `agent.run.provider_result.v1`
    combination is accepted while every other provider-result prefix,
    capability, version, or role combination is rejected; and
22. architecture guards forbid runtime registry, permission, settings, vault,
    connection, data-layer, app-runtime-loader, importlib, eval, and exec use in
    the package catalog and schema/digest modules.

## 16. Deferred Security Work

At ADR-117 acceptance, these remained production blockers for a future dynamic
agent profile:

- exact runtime provider/package identity sidecars;
- runtime artifact and staged-package revision hashing;
- active consumer/provider exact-contract intersection and binding;
- trusted installed-source provenance and stewardship policy;
- provider-returned trace identity verification everywhere;
- generic model authority fallback audit; and
- containment of unrelated invalid runtime contributions.

No package or resolved source reference may be cited as mitigation for those
findings.

ADR-118 later implements the first two items as host-derived runtime artifact
revisions and exact provider contract sidecars. It does not establish semantic
conformance, trust, routing, binding, authority, or successful invocation. The
remaining selected-scope intersection, trust, operational-semantics, policy,
and authority work is still required.

The 2026-07-31 exact response-role exception removes only the identifier-grammar
contradiction for the already-accepted provider membrane. It does not supply
the future `agent.run` semantic document, schemas, four digests, manifest
package, references, sidecars, pins, or conformance evidence, so none of these
production blockers is satisfied by the amendment itself. The finalized
first-publication `core.agent_runtime` `0.1.3` source supplies only the exact
inert package and four component/package digests recorded below; every other
blocker remains separate. Its Memory wording preserves engine-owned callback
order and adds no pre-strategy Recall constraint.

## 17. `agent.run.sequential.trusted_host.v1` Package

The declared steward is `ai.branespace.core.agent_runtime`. Exact identities
are:

```text
contract             agent.run.sequential.trusted_host.v1
semantic profile     agent.run.semantics.sequential.trusted_host.v1
request schema       agent.run.request.v1
response schema      agent.run.provider_result.v1 (schema_role=response)
```

The request schema is the closed existing v1 object containing exact schema
version `1`, one or more non-empty text goal blocks, and optional exact empty
metadata. The response-role schema is the closed existing provider-result v1
object containing exact schema version `1` and one or more non-empty text
output blocks. It carries no durable id, public response, binding, authority,
route, retry, tool, or lifecycle field.

The bounded semantic profile records the accepted ADR-123 trusted-host
sequential strategy, exact binding and host-mediated callback boundaries,
optional correlated Memory, finite computer delegation, clean-exec worker,
strict terminal proof, transient disclosure, non-resumption, and explicit
non-containment/exclusion rules. Its byte-exact document lives in the source
manifest and participates in the semantic and package digests.

The independently reproduced literal digests are:

```text
semantic profile  sha256:fd5db7a7677f9583533356b0f91fb7523ab7894408b7a91b1859aa3bc8664a30
request schema    sha256:b02da89f694c594b3849398eb1e2f42baa95e9e7f3b629cb3bb7cf419bb7672e
response schema   sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70
package           sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6
```

A standalone standard-library canonical encoder that imports no Branespace
canonicalizer, schema, digest, or catalog implementation reproduces all four
values from the raw manifest. Differential tests prove the request and
provider-result package schemas accept and reject the same closed payload
matrix as their runtime validators. The steward manifest remains inert: it
declares no provider, runtime entrypoint, runtime artifact, requirement, or
sidecar.

The standalone `ai.branespace.core.agentic_engine` `0.2.0` source candidate
references this exact package for only its
`agent_run.sequential_trusted_host` provider and declares the matching ADR-118
sidecar at runtime. A current-Core lifecycle proof resolves both steward
packages and materializes the sidecar plus the worker-only handler facet
without importing the dynamic strategy in the parent. Private fixture-only
execution now invokes that handler through typed clean-exec IPC, but these are
still compatibility and implementation facts only; real consent, computer
execution, public eligibility, immutable pins, and complete ADR-123 conformance
remain separate gates.
