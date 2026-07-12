# Exact Operation Connection Binding Specification

Date: 2026-07-11

Status: historical rejected design; non-authoritative

Authority: The proposal that incorporated this file was rejected during the
2026-07-12 baseline consolidation. This document grants no implementation or
production authority.

Governing ADR: none. Resolve the rejected proposal through
`docs/adr/LEGACY-MAP.md`; its exact original text is preserved at annotated tag
`adr-baseline-2026-07-12`.

## 1. Scope And Precedence

This specification defines only the deterministic exact-connection proof
authorized by ADR-119 if accepted. It preserves:

- ADR-075 connection lifecycle events and projections;
- ADR-078 default-connection resolution for providers that do not opt in;
- ADR-079 `model.infer.authority_scope.v1` byte-for-byte;
- ADR-080 model invocation event schemas;
- ADR-117 source contract-package semantics;
- ADR-118 runtime artifact revisions and provider contract sidecars, without
  enforcing the latter; and
- every ADR-116 agent identity and behavior.

It defines no agent bridge, role plan, admission service, trust registry,
cross-plugin connection permission, or production provider.

Where this document conflicts with ADR-119, ADR-119 governs. Where neither
speaks, the accepted earlier ADR remains authoritative.

## 2. Identity And Versioning Rule

The proof adds exactly two stable identities:

```text
provider.connection_requirement.v1
kernel.connection.operation_binding.recorded
```

The binding event payload uses integer `schema_version: 1`. Its provider
release, connection, authority, and binding fragments are part of that event
schema and have no independently selectable schema id.

The two fixed private digest domains are:

```text
configuration_digest  branespace.connection.configuration.digest.v1
binding_digest        branespace.connection.operation_binding.digest.v1
```

These labels are normative cryptographic separators, not capability contracts,
event types, permission scopes, provider declarations, or independently
selectable public records.

## 3. Common Validation

All proposed records are closed. Unknown fields fail validation.

All strings must:

- be Unicode scalar strings;
- be non-empty and unpadded unless a field explicitly permits absence;
- remain within the exact byte limits below; and
- preserve case unless the accepted owning contract already normalizes it.

All integers must be non-boolean signed 64-bit integers. Sequences are
positive. JSON values must satisfy the existing branespace JSON validation and
SQLite canonical encoding rules. Duplicate object keys, non-finite numbers,
cyclic values, and non-string object keys are invalid.

New private digest input is UTF-8 over the existing canonical SQLite JSON
encoding, prefixed by the fixed private domain and one NUL byte:

```text
"sha256:" || lowercase_hex(sha256(domain || 0x00 || canonical_json_bytes))
```

New private digests use the established `sha256:` plus 64 lowercase
hexadecimal character representation. Every inherited manifest, artifact,
contract, connection, and authority digest retains its accepted owning
contract and format. No payload contains its own digest input recursively:
`binding_digest` is computed over the complete binding payload with only that
field omitted.

## 4. Provider Connection Requirement

### 4.1 Plugin Declaration

The plugin-authored `provider.connection_requirement.v1` record is exactly:

```text
schema_id: "provider.connection_requirement.v1"
slot_id
connection_type_id
```

`slot_id` is provider-local. It is not a connection id, secret requirement
name, model id, role id, or global routing key.

The first proof permits exactly one requirement per provider. Duplicate slot
ids or connection type ids fail the entire provider runtime contribution.

### 4.2 Host Binding

The requirement is eligible only when published atomically with an exact
active provider and ADR-118 runtime artifact revision. Core associates it with:

```text
provider_id
provider_plugin_id
capability_name
activated_manifest_digest
runtime_artifact_revision
```

Those fields are host-derived and are not accepted from the requirement
payload.

For the first proof:

- `capability_name` is `model.infer`;
- the provider has exactly one context-aware handler;
- the provider plugin declares and owns `connection_type_id`;
- the connection type is active with its exact declaration digest;
- provider class is `deterministic_test`;
- data-egress class is `none`;
- no registered downstream requirement exists;
- the handler is a deterministic non-network fixture; and
- trusted test composition supplies a process-local fixture-gate object that
  plugin input cannot construct.

The requirement is scoped to that exact provider release. It does not select a
contract package or sidecar and does not claim ADR-117/ADR-118 compatibility
enforcement.

Absence preserves the plugin's otherwise accepted default-connection path. A
present but malformed, duplicate, contradictory, or ineligible requirement
rejects that plugin's complete `RuntimeContribution` atomically; unrelated
plugin contributions remain isolated. Security metadata is never silently
ignored.

Without the fixture-gate object, production runtime loading rejects every
present requirement. Architecture tests require all repo production plugins,
external discovery paths, and production composition roots to lack the gate.

### 4.3 Runtime Handle

The exact provider context exposes:

```python
connection = context.require_connection(slot_id)
```

The method accepts no connection id or fallback. An unknown slot fails closed.
The returned handle is tied to one operation, provider, requirement, and
connection. It exposes only the already accepted validated settings view and
requirement-name secret resolution behavior of ADR-078.

The handle does not expose:

- connection enumeration;
- a default connection;
- a `SecretRef`;
- a generic secret reader;
- a vault object;
- another provider's connection; or
- a durable or serializable handle token.

## 5. Exact Connection Selection

### 5.1 Selection Input

The first proof has no production CLI or HTTP surface. A test-only CLI adapter
in trusted test composition calls the transport-neutral service with command
origin `local.cli`, the process-local fixture gate, and one explicit
`connection_id`. Production CLI, `local.http`, Web Shell, and `plugin.runtime`
expose no exact-binding input and are denied before home, runtime, or storage
access. The first proof has no default, precedence lattice, provider-supplied
id, model-generated id, or sole-candidate inference.

The provider request envelope remains unchanged and cannot override the
selection.

### 5.2 Eligibility

The selected connection must:

- exist and be active;
- not be deleted;
- have the requirement's exact `connection_type_id`;
- be declared by the selected provider plugin;
- match the current activated connection type digest;
- validate against the current closed settings schema;
- have exactly the permitted secret requirement names for that connection
  type; and
- satisfy the accepted ADR-078 backend-read prerequisites.

Cross-plugin ownership is ineligible even if both plugins are active and the
caller has broad capability permission.

### 5.3 Snapshot And Configuration Digest

Core reconstructs the current connection projection from the latest applicable
canonical ADR-075 full-snapshot event and requires exact projection equality.
It records that event's id and sequence.

The private configuration-digest input contains exactly:

```text
connection_id
connection_type_id
declaring_plugin_id
connection_type_digest
settings
secret_refs
```

The digest excludes display name, status, timestamps, origin, event identity,
and raw secret values.

Any later connection `updated`, `disabled`, or `deleted` event makes the
binding stale for dispatch and disclosure. The first proof deliberately does
not search backward for a semantically equivalent older configuration or add a
second connection-revision stream.

A secret lifecycle event behind an unchanged `SecretRef` does not change the
connection snapshot. Each read resolves the current value.

## 6. Existing Authority Narrowing

The operation must already have one current ADR-079
`model.infer.authority_scope.v1` grant for the exact:

```text
caller plugin
provider id and plugin id
model id
data-egress class
connection type id
```

Core does not create a new grant. It records:

```text
authority_scope_schema_id
authority_scope_digest
grant_event_id
grant_event_sequence
```

The event id and sequence identify the exact currently effective grant fact.
Revocation, replacement, or revoke/regrant makes the recorded authority stale.

This narrowing is valid only because the existing authority already names the
provider and connection type. The proof cannot be reused for another
capability family or cross-plugin connection.

## 7. Durable Binding Event

### 7.1 Event Envelope

The event uses:

```text
event_type: kernel.connection.operation_binding.recorded
source: kernel.connections
actor_id: original caller plugin id
```

Its payload is exactly:

```text
schema_version
invocation_id
caller_plugin_id
provider_release
provider_connection_requirement
connection
authority
binding_digest
```

`schema_version` is `1`. `invocation_id` is the operation identity.

### 7.2 Provider Release

`provider_release` is exactly:

```text
provider_id
provider_plugin_id
capability_name
activated_manifest_digest
runtime_artifact_revision
```

These fields come from one immutable mounted runtime generation. Provider
class, egress class, model, connection type, authority schema, and authority
digest are reconstructed from the referenced ADR-079 grant rather than
duplicated here.

### 7.3 Requirement Record

`provider_connection_requirement` is the complete plugin-authored three-field
record from Section 4. It is compared byte-for-byte with the selected mounted
runtime declaration and is covered by the outer binding digest.

### 7.4 Connection Record

`connection` is exactly:

```text
connection_id
connection_type_id
declaring_plugin_id
connection_type_digest
snapshot_event_id
snapshot_event_sequence
configuration_digest
```

It contains no settings or secret refs. Inspection follows
`snapshot_event_id`, validates the ADR-075 full snapshot, and recomputes the
configuration digest.

### 7.5 Authority Record

`authority` is exactly:

```text
scope_schema_id
scope_digest
grant_event_id
grant_event_sequence
```

Inspection follows `grant_event_id`, validates the canonical scoped grant,
requires the recorded sequence, and recomputes the scope digest.

### 7.6 Prohibited Content

No nested field may contain:

- a provider request or response;
- goal, prompt, message, memory, filesystem, stdout, or stderr content;
- raw settings;
- a `SecretRef`;
- raw secret material;
- an object-store address;
- a Job, Run, or Move id; or
- an agent bridge, role, plan, admission, or budget record.

## 8. Transaction And Dispatch Algorithm

The command performs these steps in order:

1. Require the host-only fixture gate and `local.cli` origin; deny every other
   composition or origin before runtime or storage access.
2. Validate the model request, explicit provider/model route, requirement slot,
   and explicit connection id.
3. Resolve one immutable mounted runtime generation and retain its read lease.
4. Validate the provider release and requirement from that generation.
5. Validate the current connection and existing ADR-079 authority.
6. Construct the complete candidate binding payload and digest.
7. Acquire the operation controller.
8. Begin one SQLite `BEGIN IMMEDIATE` transaction.
9. Revalidate runtime generation, provider release, requirement, connection projection,
   latest connection lifecycle event, authority grant, and invocation phase.
10. Query the exact invocation id. Only zero binding/start facts may proceed.
    Every pre-existing, partial, duplicate, malformed, or contradictory state
    blocks this invocation command and dispatches nothing. Historical state is
    available only through read-only inspection.
11. Append the binding event.
12. Append the unchanged ADR-080 model-start event in the same transaction.
13. Commit.
14. Strictly read back exactly one matching binding/start pair.
15. Create the operation-scoped exact provider context.
16. Invoke the deterministic non-network provider once.
17. Persist terminal model and trace facts through the accepted paths.
18. Close the scope and revoke every retained handle.

No provider code runs before Step 14 succeeds. Only the in-process attempt that
appended the pair may continue to Steps 15-18. A later retry that finds any
existing pair fails closed and never reports invocation success or replays the
provider.

If commit acknowledgement is lost, a fresh connection probes only the exact
invocation id. A complete matching pair proves commit. The still-running
publisher may continue only while it retains its process-local controller and
after it repeats strict readback and live revalidation. A later retry reports
an existing-invocation conflict and never dispatches. No pair means rolled
back. A partial, duplicate, malformed, unavailable, or contradictory result is
failure. No external object or pin is reconciled.

## 9. Bounded Persistence Lookups

One data-layer migration adds only narrow partial expression indexes over the
existing append-only `events` table:

1. connection lifecycle events by valid text `connection_id` and descending
   sequence;
2. scoped grant/revoke events by the complete accepted grant key and descending
   sequence;
3. exact binding events by valid text `invocation_id`; and
4. model-start events by valid text `invocation_id`.

Each recognized family also has a guarded partial malformed-key index. A
malformed event attributable to the selected key denies that operation. A
recognized row whose key cannot be attributed makes the exact proof path
unavailable until repaired; it does not affect legacy paths.

Latest connection and grant queries read at most the newest matching event.
Binding and model-start queries read at most two matching rows so duplicates
cannot be hidden. Direct event-id reconstruction uses the existing primary-key
lookup. Queries do not fall back to global event-family scans.

No generic event-route table, route identity, projection writer, backfill
protocol, or authority cache is added. The migration contains indexes only.

## 10. Disclosure Revalidation

Immediately before returning validated settings and before each secret read,
the host revalidates:

- the scope is open;
- operation and provider identity;
- requirement and runtime generation;
- current connection status and projection;
- latest connection lifecycle event id and sequence;
- configuration digest;
- current authority grant event id and sequence; and
- requested requirement name against the activated connection type.

The provider never supplies any of those identities.

The accepted deterministic fixture serializes its in-process operation scope.
This proposal does not hold a SQLite writer transaction across arbitrary
provider execution and does not claim a process-shared lock for every vault
backend. Production use requiring stronger concurrent mutation semantics is a
separate decision.

## 11. Inspection

Historical inspection is read-only and returns:

```text
integrity: valid | invalid | unavailable
current_eligibility: eligible | stale | revoked | unavailable | not_checked
```

Historical integrity validates:

- exactly one binding event and one model-start event;
- equal invocation and caller identities plus exact provider-release agreement
  with the model-start capability and provider fields;
- paired model-start command name and origin equal the accepted trusted local
  model-inference command and `local.cli`;
- the referenced ADR-079 scope's provider id/plugin/class, model id,
  data-egress class, connection type, schema id, and digest equal the
  corresponding model-start fields;
- the binding connection type equals both the authority scope and model-start
  connection type;
- the model-start request/response schema ids are the exact accepted
  deterministic `model.infer` fixture schemas;
- the model-start persistence flags remain false;
- closed event payload and size;
- binding digest;
- referenced connection snapshot event and recomputed configuration digest;
- referenced grant event and recomputed authority digest;
- exact requirement and provider release; and
- absence of prohibited content.

Current eligibility additionally re-resolves current runtime, provider
release, requirement, connection, lifecycle event, and authority. Current
replacement or revocation does not rewrite a historically valid fact.

Inspection never invokes a plugin, resolves a secret value, or appends an
event.

## 12. Exact Limits

```text
provider requirements per provider                 1
slot id UTF-8 bytes                               128
general identity UTF-8 bytes                      255
invocation id UTF-8 bytes                          255
digest characters                                  71
binding event canonical UTF-8 bytes             32768
JSON nesting levels                                 32
exact binding events per invocation                  1
model-start events per exact invocation               1
connection snapshot events followed                  1
authority grant events followed                      1
```

Oversized input fails before event append or provider dispatch.

## 13. Failure Codes

The exact path uses stable bounded reasons including:

```text
exact_connection_not_requested
exact_connection_fixture_unavailable
provider_connection_requirement_missing
provider_connection_requirement_invalid
provider_connection_requirement_ambiguous
provider_connection_owner_mismatch
exact_connection_id_missing
exact_connection_unavailable
exact_connection_type_mismatch
exact_connection_projection_invalid
exact_connection_snapshot_stale
exact_connection_configuration_invalid
model_authority_unavailable
model_authority_stale
operation_binding_invalid
operation_binding_conflict
operation_binding_commit_unknown
operation_binding_readback_failed
operation_binding_stale
provider_dispatch_denied
```

Errors do not echo request content, settings, secret refs, secret values,
provider exceptions, or malformed durable payloads.

## 14. Acceptance Matrix

Acceptance requires tests proving:

- closed requirement and binding-event schemas;
- canonical digest and size vectors;
- exact configuration and binding digest-domain labels are distinct and fixed;
- the fixture requires host-only test composition, `deterministic_test`,
  `none` egress, no downstream requirement, and a non-network handler;
- production CLI/HTTP/plugin-runtime surfaces expose no exact connection input,
  and production or externally discovered declarations cannot obtain the
  fixture gate;
- default ADR-078 behavior unchanged for non-opt-in providers;
- explicit exact selection never falls back to a default;
- provider request metadata cannot replace the selected connection;
- selected provider owns the connection type;
- connection type, declaration digest, settings, and secret requirements match;
- float-valued finite settings remain eligible under the existing JSON codec;
- existing ADR-079 authority bytes and matching remain unchanged;
- exact connection selection is a strict subset of the accepted authority;
- binding, authority, and model-start provider/model/egress/connection/schema/
  command fields have exact cross-equality;
- cross-plugin and mismatched-type connections fail before event append;
- binding and model-start events commit together or not at all;
- every pre-existing pair blocks invocation replay and reports no new success;
- partial, duplicate, malformed, and contradictory pairs fail closed;
- narrow connection, grant, binding, model-start, and malformed-key indexes
  serve every exact lookup without a global event scan;
- committed, rolled-back, and unknown acknowledgement outcomes are covered;
- only the live publisher may dispatch after a proven committed outcome;
  retries and recovery never replay an existing started invocation;
- update, disable, delete, grant revoke, and revoke/regrant invalidate use;
- secret rotation behind one ref reads the current value without changing the
  historical connection digest;
- retained handles fail after close;
- provider dispatch occurs only after strict pair readback;
- fresh-process inspection reconstructs the binding after source replacement;
- binding, model-start, and trace facts duplicate no raw setting, secret ref,
  secret value, provider request, or provider response; existing ADR-075
  connection snapshots and ADR-082 validated response delivery remain
  unchanged;
- no object-store, trust-registry, connection-revision, security-route, agent,
  Job, Run, or Move implementation is added; and
- focused, full, architecture, lint, format, diff, security, and independent
  documentation checks pass.

## 15. Deferred Design

This specification does not reserve identities for:

- public or internal dynamic agent protocols;
- engine bridges or role requirements;
- memory, computer-resource, tool, or child-agent roles;
- static admission selection, plans, bundles, or events;
- role budgets, observation policies, or role authority;
- package-source or provider-release trust registries;
- cross-plugin or per-connection permission;
- production network dispatch;
- process-shared vault fencing; or
- large durable authority-fact storage.

Those boundaries require demonstrated consumers and separate acceptance.
