# Direct-Supervised Computer Execution Contract

Date: 2026-07-22

Status: Accepted normative companion to ADR-122

Authority: This document inherits only ADR-122's Accepted status and scope.

Governing ADR: ADR-122. No other ADR incorporates this file.

ADR-175 amends ADR-122 for selected Core persistence. SQLite is the bundled
default; each adapter must preserve the ordering, atomicity, fresh reservation
readback and uncertainty rules below. No direct or delegated authority changes.

## 1. Scope

This companion fixes the first direct-supervised `computer.execute` profile:
the safe resource projection, private operation binding, one-use human
authorization, metadata-only durability, provider callback membrane, and
matching CLI and HTTP surfaces. It contains mechanical detail only; ADR-122
owns the architecture choice and tradeoffs.

This profile is synchronous and direct-operator only. It creates no Job, Run,
Move, agent role, Run delegation, public cancellation command, artifact, PTY,
background session, administrator authority, isolation claim, or generic
capability-invocation path. Those remain separately gated.

## 2. Exact V1 Identities

```text
profile                         computer.execute.direct_supervised.v1
safe resource descriptor        computer.resource.descriptor.trusted_host.v1
provider resource declaration   computer.resource.declaration.trusted_host.v1
resource inspection record      computer.resource.inspect_record.v1
runtime resource resolver       computer.resource.resolver.trusted_host.v1
private operation binding       computer.execute.binding.trusted_host.v1
displayed operation plan        computer.execute.plan.direct_supervised.v1
supervised challenge            computer.execute.supervised_challenge.v1
supervised authority            computer.execute.supervised_authority.v1
operation record                computer.execute.operation_record.v1
operation inspection            computer.execute.operation_inspection.v1
prepare request                 computer.execute.prepare_request.direct_supervised.v1
challenge packet                computer.execute.challenge_packet.direct_supervised.v1
prepare result                  computer.execute.prepare_result.direct_supervised.v1
intent fact                     computer.execute.intent.v1
terminal fact                   computer.execute.terminal.v1
provider context                computer.execute.provider_context.v1
direct result                   computer.execute.direct_result.v1
trusted-host warning            computer.execute.warning.trusted_host.v1
execution callback              computer.execute.callback.trusted_host.v1
local presenter                 computer.execute.presenter.local_cli_controlling_tty.v1
approval method                 computer.execute.approval.controlling_tty_exact_phrase.v1
sealed limits                   computer.execute.limits.direct_supervised.v1
direct policy                   computer.execute.policy.direct_supervised.v1
binding digest                  computer.execute.binding_digest.v1
descriptor digest               computer.resource.descriptor_digest.v1
principal digest                computer.resource.principal_digest.v1
physical lock digest            computer.resource.physical_lock_digest.v1
limits digest                   computer.execute.limits_digest.v1
policy digest                   computer.execute.policy_digest.v1
plan commitment                 computer.execute.plan_commitment.hmac_sha256.v1
authority digest                computer.execute.supervised_authority_digest.v1
HTTP request digest             computer.execute.http_idempotency_request_digest.v1
physical-resource quarantine    computer.execute.resource_quarantine.v1
```

The accepted provider request and response remain
`computer.execute.request.trusted_host.v1` and
`computer.execute.response.trusted_host.v1`. This companion does not change
their package digests or platform semantics.

The direct command and query names are:

```text
kernel.computer_resources.list
kernel.computer_executions.prepare_supervised
kernel.computer_executions.approve_supervised
kernel.computer_executions.execute_supervised
kernel.computer_executions.inspect
```

The approval command admits only trusted `local.cli`. Prepare and execute
admit `local.cli`, and the private HTTP composition path may supply
authority-verified `local.http`. None is a generic command bus entry.

## 3. Limits

Untrusted inbound counts and byte lengths are checked at their streaming trust
boundary before further copying, persistence, or any runtime loading triggered
by that input. Resolver outputs are checked immediately after the bounded
resolver call and before projection, persistence, or execution. Lengths are
UTF-8 lengths unless stated otherwise.

```text
maximum mounted safe resource descriptors                         256
maximum safe descriptor canonical bytes                         32768
maximum advertised shell profiles per descriptor                   16
maximum bounded identifier UTF-8 bytes                             255
maximum opaque revision UTF-8 bytes                               255
maximum authority-scope UTF-8 bytes                              8192
maximum display label bytes                                       256
maximum platform release/build/architecture bytes each             128
maximum absolute executable bytes                                4096
maximum absolute working-directory bytes                         4096
maximum argument count                                             128
maximum one argument bytes                                        8192
maximum aggregate argument bytes                                 65536
maximum Windows command-line UTF-16 code units                    32767
maximum canonical displayed-plan bytes                           65536
maximum authenticated HTTP request-body bytes                   131072
maximum canonical prepare-request bytes                         131072
maximum canonical challenge-packet bytes                        131072
maximum canonical prepare-result bytes                          262144
maximum retained stdout bytes per operation                     786432
maximum retained stderr bytes per operation                     786432
maximum simultaneous operations per physical resource                1
challenge-token entropy bytes                                      32
canonical challenge-token ASCII characters                         43
supervised challenge lifetime seconds                              300
maximum active prepared-or-approved challenges database-wide        256
maximum active challenges per authority-scope/physical-resource       1
maximum controlling-terminal approval-packet bytes              131072
maximum one controlling-terminal phrase bytes                        80
HTTP Idempotency-Key bytes                                         128
```

The host v1 ceilings are a 120,000-millisecond deadline, 786,432 bytes for
each stream, 128 arguments, 8,192 bytes per argument, 65,536 aggregate
argument bytes, and concurrency one. Provider-declared limit values are the
exact effective sealed values and may only narrow those ceilings. The exact
valid ranges are: positive `deadline_milliseconds` at most 120,000; positive
`stdout_bytes` and `stderr_bytes` at most 786,432; `argument_count` from 1
through 128; positive `argument_bytes` at most 8,192;
`aggregate_argument_bytes` from `argument_bytes` through the lesser of 65,536
and `argument_count * argument_bytes`; and
`concurrency=1`. POSIX requires `command_line_limit=null` and
`command_line_unit=none`; Windows requires exactly
`command_line_limit=32767` and `command_line_unit=utf16_code_units`. An
out-of-range or widened declaration rejects the provider contribution. Core
validates and copies the exact declared values without widening, clamping,
substitution, or negotiation; those same values appear in the descriptor and
provider context, are enforced before and during callback, and feed the limits
and policy digests. The initial first-party local provider declares
`deadline_milliseconds=120000`. Deadline, stream, argument, command-line, and
concurrency values form the complete sealed limit record and are never request
fields.
Policy and limits are immutable within one mounted generation; changing either
creates a new generation and invalidates stale authority.

Cancellation and cleanup mechanics are immutable semantics of the accepted
contract and exact provider artifact. They are never advertised, overridden
by a request, or included in `limits_digest`. Artifact drift rotates the
private binding and mounted generation.

A bounded identifier is an exact built-in string of Unicode scalars matching
`^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$` and occupying at most 255 UTF-8
bytes. This existing lowercase dotted grammar applies to
`provider_resource_id`, `shell_profile_id`, `dialect_id`, and every
non-literal schema, profile, capability, provider, plugin, steward, contract,
transport, presenter, approval, warning, command, and event identity.
`executable_revision` and `provider_principal_revision` are instead opaque
exact built-in strings of Unicode scalars occupying 1 through 255 UTF-8 bytes,
with no NUL or leading or trailing Unicode whitespace; they are not dotted
identifiers. `authority_scope` is a separate exact built-in string of Unicode
scalars occupying 1 through 8,192 UTF-8 bytes, with no NUL or leading or
trailing Unicode whitespace. It is preserved byte-for-byte after validation,
is never normalized, is not an identifier, and may contain the scope-specific
syntax shown in the fixed vector.

## 4. Runtime Resource Resolution

An activated provider registers its facet through exactly:

```text
declare_computer_resource_resolver(provider_id, resolver)
resolver() -> ComputerResourceDescriptorDeclaration
```

The resolver is synchronous, zero-argument, non-generator, and non-coroutine.
One provider declares exactly one resolver and exactly one resource. Duplicate
provider declarations, another signature, arbitrary objects, or mutation
after registration reject the entire plugin contribution.

`ComputerResourceDescriptorDeclaration` is the immutable runtime form of
`computer.resource.declaration.trusted_host.v1`. It contains exactly
`schema_id`, private `provider_resource_id`, private
`provider_principal_revision`, `display_label`, `target_kind`,
`platform_family`, `platform_release`, `platform_build`, `architecture`,
`shell_profiles`, `principal_class`, `trust_class`, `containment`,
`affordances`, and `limits`, using the closed nested records in Section 4.1.
The provider authors only those bounded claims. The host independently checks
local platform/principal facts and authors the resource reference, descriptor
revision/digest, contract fields, physical identity, provider binding, and
readiness. A declaration shell item contains `shell_profile_id`, absolute
`executable`, bounded `executable_revision`, and `dialect_id`. Core validates,
copies, hashes, and binds that claim and rejects repeated drift; it does not
inspect or hash OS executables. First-party provider conformance must prove the
claim reflects its platform shell.

`provider_principal_revision` is only an opaque provider-authored,
generation-local drift sentinel. It is not Core's principal identity, is never
compared with the trusted host adapter's principal revision, and cannot
override a host fact. Core byte-snapshots it only in the mounted process-local
resource seal and requires byte equality on same-generation re-resolution. It
is never copied into a descriptor, binding, digest, event, database row, or
inspection. Drift makes the resource unavailable before T1 and requires a new
mounted generation and private binding; it does not rotate the safe descriptor
or physical-resource lock. The independently host-derived `principal_digest`
is the complete durable principal binding.

The exact provider also registers exactly one context-aware two-argument
execution handler:

```text
handler(ComputerExecutionRequest, ComputerExecutionProviderContext)
    -> ComputerExecutionResponse
```

It must have the exact host-observed `(request, context)` calling convention;
legacy one-argument, variadic, generator, coroutine, or additional-required-
argument handlers are ineligible.

Resolver publication requires an active `computer.execute` provider descriptor
with `critical` risk, the exact source contract reference, exactly one accepted
ADR-118 runtime sidecar for the computer contract, the pinned activated
manifest digest and artifact revision, and resolver code from that same
verified artifact snapshot. The host invokes it only after mount, then requires
the resolved platform and transport to match that sidecar.

A resolver-only provider may publish its safe resource while its handler is
absent; it is inspectable but execution-ineligible. Execution eligibility later
requires exactly one strict two-argument handler from the same verified
snapshot plus Section 13's supervisor gate. Handler absence does not discard
the safe descriptor, while any duplicate, mismatch, drift, or malformed
declaration fails its owning contribution closed.

Resource inspection wraps the descriptor in
`computer.resource.inspect_record.v1`, containing exactly `schema_id`, the
closed `descriptor`, Boolean `execution_ready`, and nullable bounded
`unavailable_code`. The code is exactly `resource_quarantined`,
`handler_missing`, or `supervisor_unavailable`, in that precedence order when
more than one applies; it is null if and only if `execution_ready=true`.
Resolver, contract, sidecar, or descriptor-validation failure omits the
resource record rather than projecting unsafe partial data. Readiness is host
operational inspection, not part of the immutable descriptor. Prepare requires
`execution_ready=true` and the exact callable supervisor proxy; inspection
alone never authorizes execution.

These are computer-specific runtime facets, not the broad generic provider
context and not plugin-importable services. Section 13's supervisor gate must
also pass before the execution handler can become callable.

The host calls a resolver only from one sealed mounted runtime generation and
validates its complete bounded result. Resolution invokes no computer
execution and grants no authority. The resolver cannot receive a database,
event appender, runtime registry, capability invoker, secret store, service
locator, command dispatcher, authority token, or another plugin's object.

The safe descriptor contains exactly these semantic categories:

```text
schema id; opaque resource reference; descriptor revision and digest
bounded display label and target kind
platform family, release/build, and architecture
contract and argument-transport identities
advertised absolute shell paths, shell-profile ids, and dialect ids
principal class; trust class; containment claim
filesystem, network, persistence, stdin, PTY, streaming, and background affordances
sealed deadline, stream, argument, command-line, and concurrency limits
```

It contains no selected-provider or implementation-plugin identity, runtime or
manifest revision, policy, authority, physical-resource lock id, raw OS
principal identifier, environment, secret, route, callable, module, source
path, or database fact. The inert Core contract-steward id is intentionally
public. The opaque resource reference is scoped to one mounted generation. It
is neither a bearer token nor a provider selector.

A resource reference dies with its mounted process generation. Standalone CLI
`computer-resources list` is diagnostic; its references cannot be supplied to
a later CLI process. CLI execute mounts once, presents the safe resources, and
requires explicit controlling-terminal selection within that same foreground
process before prepare, approve, and execute. It never selects by registry
order, sole availability, provider id, or a stale reference. HTTP list and
prepare may share a reference only within the same mounted server generation.

Core derives the private `computer.execute.binding.trusted_host.v1` record. It
contains the profile and capability; mounted generation; exact provider and
plugin; activated manifest and artifact revisions; steward, contract, digest,
and runtime sidecar; resource reference, id, revision, and descriptor digest;
host-derived physical-resource lock id; platform, principal, trust, and
containment classes; principal, policy, and limits digests; and binding digest.
No plugin may author or override those host facts.

For a local current-user host, Core maps every provider alias for the same
local node and effective OS principal to one stable opaque physical-resource
lock id. The mapping is independent of provider id, plugin id, contract alias,
resource reference, descriptor revision, runtime generation, and process
restart. Provider claims may narrow equivalence but may never split an
identity the trusted host adapter proves is the same physical authority.

For v1, `principal_digest` is `sha256:` over canonical bytes for the exact
envelope below. The trusted host adapter independently obtains and verifies
the platform principal revision; it is distinct from and never compared with
the provider drift sentinel. Its raw value is transient and never stored or
exposed. This host-derived digest is the complete durable principal binding.

```text
{"canonical_json_protocol":"branespace.canonical_json.v1",
 "digest_protocol":"computer.resource.principal_digest.v1",
 "principal":{"platform_family":...,
              "principal_class":"current_user",
              "principal_revision":<host-verified transient value>}}
```

Within one local Core database, `physical_resource_lock_id` is the `sha256:`
digest of this exact constant envelope:

```text
{"canonical_json_protocol":"branespace.canonical_json.v1",
 "digest_protocol":"computer.resource.physical_lock_digest.v1",
 "resource":{"containment":"none",
             "principal_class":"current_user",
             "target_kind":"local_current_host",
             "trust_class":"trusted_host"}}
```

It deliberately excludes provider, plugin, contract, resource id/reference,
descriptor revision, generation, platform, and principal revision. That
conservative DB-local identity collapses every alias capable of using the same
ambient current-user host authority.

### 4.1 Closed Record Schemas

Every object below is closed: an omitted required field, unknown field, wrong
literal, non-canonical UUID, non-UTC timestamp, unsupported enum, or value over
Section 3's limit is invalid. UUIDs use lowercase canonical RFC 4122 text;
timestamps use UTC RFC 3339 seconds with `Z`; `sha256` and HMAC values use the
exact encodings in Section 5. Lists are immutable arrays and all integers are
non-Boolean signed 64-bit integers in their stated ranges.

`computer.resource.descriptor.trusted_host.v1` contains exactly:

```text
schema_id: literal schema identity
resource_reference: generation-local UUID
descriptor_revision: sha256 digest equal to descriptor_digest
descriptor_digest: sha256 digest
display_label: non-empty string
target_kind: local_current_host
platform_family: macos | linux | windows
platform_release: non-empty string
platform_build: string, possibly empty
architecture: non-empty string
contract_steward_plugin_id: ai.branespace.core.computer_resources
contract_id: one exact ADR-122 platform contract
contract_digest: its exact accepted package digest
argument_transport_id: posix_argv | windows_create_process_msvcrt
shell_profiles: array of closed shell-profile records
principal_class: current_user
trust_class: trusted_host
containment: none
affordances: one closed affordance record
limits: one closed limit record
```

A safe shell-profile record contains exactly `shell_profile_id`, absolute
`executable`, provider-declared `executable_revision`, and `dialect_id`, all
non-empty strings.
The affordance record contains exactly `filesystem=ambient`,
`network=ambient`, `persistence=ambient`, `stdin=eof`, `pty=unsupported`,
`streaming=buffered`, `background=unsupported`, and
`descendant_lifetime=unmanaged`; these are truthful closed enums, not Booleans
or containment claims. The limit record contains exactly
`schema_id=computer.execute.limits.direct_supervised.v1` and integer
`deadline_milliseconds`, `stdout_bytes`, `stderr_bytes`, `argument_count`,
`argument_bytes`, `aggregate_argument_bytes`, and `concurrency`, plus
`command_line_limit` and `command_line_unit`. POSIX uses null/`none`; Windows
uses 32767/`utf16_code_units`. Executable and working-directory byte maxima
are fixed request-schema validation bounds from Section 3, not mutable or
advertised members of the sealed limit record. The host
authors the resource reference, trusted platform facts, and bounded safe
projection after validating resolver declarations. It hashes the safe
descriptor semantic fields, excluding `resource_reference`,
`descriptor_revision`, and `descriptor_digest`, in the exact envelope
`{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"computer.resource.descriptor_digest.v1","descriptor":<closed-semantic-fields>}`.
The resulting `sha256:` value is both the content-derived descriptor revision
and descriptor digest; there is no mutable counter.

`computer.execute.binding.trusted_host.v1` contains exactly:

```text
schema_id, profile_id, capability_name
host_generation_id
provider_id, provider_plugin_id
activated_manifest_digest, runtime_artifact_revision
contract_steward_plugin_id, contract_id, contract_digest
runtime_sidecar_steward_plugin_id, runtime_sidecar_contract_id,
  runtime_sidecar_contract_digest
resource_reference, provider_resource_id
resource_descriptor_revision, resource_descriptor_digest
physical_resource_lock_id
platform_family, principal_class, principal_digest
trust_class, containment
policy_digest, limits_digest, binding_digest
```

The schema/profile/capability/trust/containment fields are their literals from
Sections 2 and 4. Generation and resource references are UUIDs; descriptor
revision equals the descriptor digest; ids are bounded non-empty identifiers;
all `*_digest` fields are `sha256` values. Runtime-sidecar fields equal the
source package tuple and are repeated to make that equality independently
checkable.

The binding is an immutable domain value, not a fourth durable table. T1
persists its complete exact record only inside the canonical intent event. The
operation table is a bounded projection referencing that intent event; it does
not duplicate or become authority for the binding.

The closed `computer.execute.policy.direct_supervised.v1` record contains
exactly `schema_id`, `profile_id`, `actor_id=local.node.operator`, ordered
`allowed_origins=[local.cli,local.http]`, `risk_class=critical`,
`trust_class=trusted_host`, `containment=none`, `presenter_id`,
`approval_method`, integer `challenge_lifetime_seconds=300`, and
`limits_digest`. No request or provider can supply it.

The three sensitive transport DTOs are closed:

```text
computer.execute.prepare_request.direct_supervised.v1
  schema_id
  resource_reference
  request: exact computer.execute.request.trusted_host.v1

computer.execute.challenge_packet.direct_supervised.v1
  schema_id
  challenge_id
  challenge_token
  resource_reference
  request: exact computer.execute.request.trusted_host.v1

computer.execute.prepare_result.direct_supervised.v1
  schema_id
  challenge_packet: exact challenge-packet DTO above
  plan: exact closed computer.execute.plan.direct_supervised.v1 object
  plan_commitment
  fingerprint
```

Unknown fields, alternate packet shapes, and request coercion are rejected.
The token is exactly the Section 5 canonical 43-character value and its field
is representation- and log-redacted. The fingerprint is exactly 16 lowercase
hexadecimal characters derived in Section 5. The byte limits in Section 3
apply after canonical validation. HTTP prepare accepts only the prepare request
and returns only the prepare result. The exact challenge packet—without a
separate execute or approval variant—is both the HTTP execute body and the
controlling-terminal approval packet. Every HTTP response or error involving
these DTOs is `Cache-Control: no-store`.

`computer.execute.supervised_challenge.v1` contains exactly:

```text
schema_id, challenge_id, profile_id
state: prepared | approved | consumed | expired | invalidated
actor_id: local.node.operator
command_name: kernel.computer_executions.execute_supervised
command_origin: local.cli | local.http
authority_scope
presenter_id, approval_method
host_generation_id, resource_reference
physical_resource_lock_id
binding_digest, policy_digest, limits_digest
plan_commitment, fingerprint
request_schema_id, warning_id
issued_at, expires_at, state_changed_at
approved_at: UTC timestamp | null
consumed_at: UTC timestamp | null
authority_id: UUID | null
operation_id: UUID | null
invalidation_code: expired | generation_changed | binding_changed |
  policy_changed | limits_changed | presenter_denied | replaced | null
```

`state_changed_at` equals `issued_at` initially. On every successful state
compare-and-set, including expiry or invalidation, it is the transition's host
UTC timestamp and must be greater than or equal to the prior value. Timestamps
have second precision, so two transitions may legitimately share that second;
the exact row identity, expected prior state, and compare-and-set prevent
ambiguity. `approved_at` and `consumed_at` equal their respective transition's
`state_changed_at`. Nullability is state-dependent. `prepared` has all five
trailing transition fields null. `approved` has only `approved_at` non-null.
`consumed` has `approved_at`, `consumed_at`, `authority_id`, and `operation_id`
non-null and `invalidation_code` null. `expired` or `invalidated` has a
non-null bounded invalidation code, no authority/operation, and may retain an
earlier `approved_at`. `expired` requires code `expired`; `invalidated`
requires one of the other codes. The fingerprint is exactly the Section 5
derivation.

`computer.execute.supervised_authority.v1` contains exactly:

```text
schema_id, authority_id
authority_form: supervised
actor_id: local.node.operator
command_origin, authority_scope
presenter_id, approval_method
challenge_id, operation_id, host_generation_id
binding_digest, policy_digest, limits_digest, plan_commitment
approved_at, consumed_at, expires_at
authority_digest
```

It is created already consumed and can authorize only its exact operation. It
has no renewal, widening, rebinding, refund, or reusable token.

`computer.execute.operation_record.v1` contains exactly:

```text
schema_id, operation_id, profile_id
state: intent_recorded | terminal_recorded
actor_id: local.node.operator
command_name: kernel.computer_executions.execute_supervised
command_origin, authority_scope
challenge_id, authority_id, authority_digest
binding_digest, policy_digest, limits_digest, plan_commitment
physical_resource_lock_id
request_schema_id, warning_id
http_idempotency_request_digest: sha256 digest | null
intent_event_id
terminal_event_id: UUID | null
provider_outcome: launch_failed | completed | cancelled |
  deadline_exceeded | output_limit_exceeded | null
created_at, updated_at
```

CLI requires null HTTP digest; HTTP requires it. `intent_recorded` has no
terminal id/outcome; `terminal_recorded` has both. Uncertainty performs no
post-intent mutation: the durable row stays `intent_recorded`. Inspection and
startup derive the host result `outcome_unknown` and quarantine from an intent
without a valid matching terminal; `outcome_unknown` is never a stored
operation state.

`computer.execute.resource_quarantine.v1` is a derived read model, not another
event or independently mutable record. It contains exactly `schema_id`,
`physical_resource_lock_id`, `operation_id`, `intent_event_id`,
`reason=intent_without_terminal`, and `since` copied from the intent time. It
exists if and only if the authoritative intent has no valid matching terminal.

`computer.execute.operation_inspection.v1` contains exactly `schema_id`,
closed `operation`, closed `authority`, closed `binding`, closed `policy`,
closed `limits`, nullable closed `quarantine`, and Boolean
`terminal_present`. The operation's authority id/digest must equal the
authority record; the authority's challenge/operation ids and binding,
policy, limits, and plan digests must equal the operation. Recomputed nested
binding, policy, and limits digests must equal every corresponding reference.
The operation's `intent_event_id` must identify the exact canonical intent
event; its payload operation, profile, command, actor, origin, authority,
challenge, digest, plan, request-schema, warning, HTTP-digest, and
physical-lock fields must equal the operation, and its nested binding, policy,
and limits values must equal the returned values. The binding's physical lock
must equal the operation and intent, and its host generation must equal the
authority and consumed challenge. That consumed challenge must in turn name
the returned authority and operation and equal their generation, binding,
policy, limits, plan, actor, origin, scope, presenter, approval, and time
references.

A quarantine, when present, must name the same operation, intent event, and
physical-resource lock. When the operation has a `terminal_event_id`, it must
identify the exact canonical terminal event whose operation, intent,
authority, binding, policy, and limits ids/digests equal the returned
operation, intent, authority, and nested records. `terminal_present=true` if
and only if that valid matching terminal event exists and the operation is
`terminal_recorded`; then quarantine is null. When false, the operation remains
`intent_recorded` and quarantine is non-null.

Authenticated operation inspection may expose provider/plugin provenance only
inside this private binding projection. Safe resource listing never exposes
it. Inspection never exposes request content, challenge token, plan content,
stdout, stderr, provider response, exception, idempotency key, or secret.

The provider context `computer.execute.provider_context.v1` contains exactly
`schema_id`, `operation_id`, `deadline_monotonic_ns`, a closed immutable
`limits` value, and one operation-affine cancellation probe. It is process
local, non-serializable, non-durable, and revoked when the callback returns.

The two canonical event payloads are closed.
`computer.execute.intent.v1` contains exactly:

```text
schema_id
operation_id, profile_id
command_name: kernel.computer_executions.execute_supervised
actor_id: local.node.operator
command_origin, authority_scope
challenge_id, authority_id, authority_digest
binding: full computer.execute.binding.trusted_host.v1 record
policy: full computer.execute.policy.direct_supervised.v1 record
limits: full computer.execute.limits.direct_supervised.v1 record
plan_commitment, physical_resource_lock_id
request_schema_id, warning_id
http_idempotency_request_digest: sha256 digest | null
request_content_persisted: false
response_content_persisted: false
recorded_at
```

`computer.execute.terminal.v1` contains exactly:

```text
schema_id
operation_id, intent_event_id
authority_id, authority_digest
binding_digest, policy_digest, limits_digest
provider_outcome
streams_present
termination_kind: exit_code | signal | null
termination_code: integer | null
stdout_retained_byte_count: integer | null
stdout_complete: Boolean | null
stderr_retained_byte_count: integer | null
stderr_complete: Boolean | null
request_content_persisted: false
response_content_persisted: false
recorded_at
```

Cross-field response rules remain those of ADR-122's accepted response
contract. `launch_failed` and pre-launch `cancelled`/`deadline_exceeded` set
`streams_present=false` and all termination/stream fields null. Every outcome
that requires observations sets `streams_present=true` and the required
termination and stream summaries; no raw stream bytes are durable.

## 5. Canonical Digests And Private Plan Commitment

Limits, policy, binding, authority, and HTTP request digests are `sha256:`
plus lowercase SHA-256 over exact `branespace.canonical_json.v1` bytes in a
domain-separated envelope. They contain metadata only. The generic JSON
idempotency helper is not authority for these domain digests.

The exact self-excluding envelopes are:

```text
limits = {
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "computer.execute.limits_digest.v1",
  "limits": <closed limits record>
}

policy = {
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "computer.execute.policy_digest.v1",
  "policy": <closed policy record>
}

binding = {
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "computer.execute.binding_digest.v1",
  "binding": <closed binding record with binding_digest omitted>
}

authority = {
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "computer.execute.supervised_authority_digest.v1",
  "authority": <closed authority record with authority_digest omitted>
}
```

The HTTP digest envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol: computer.execute.http_idempotency_request_digest.v1
request:
  binding_digest
  challenge_id
  plan_commitment
  request_schema_id: computer.execute.request.trusted_host.v1
scope:
  authority_scope
  command_name: kernel.computer_executions.execute_supervised
  command_origin: local.http
  profile_id: computer.execute.direct_supervised.v1
```

The `request` and `scope` values are closed nested objects under one canonical
top-level object. This digest contains no caller plugin, raw request, token,
output, selected-provider field, or idempotency key. `binding_digest` already
commits the exact provider transitively, allowing duplicate-first
classification from durable challenge metadata without mounting a runtime.
The key participates in registry lookup scope, not the request digest.

The plan envelope contains exactly `canonical_json_protocol`,
`digest_protocol`, and one closed `plan` object. That object contains exactly
`schema_id`, `profile_id`, `challenge_id`, `host_generation_id`,
`command_name`, `command_origin`, `actor_id`, `authority_scope`,
`presenter_id`, `approval_method`, `resource_reference`, `binding_digest`,
`policy_digest`, `limits_digest`, `issued_at`, `expires_at`, `warning_id`,
`request_schema_id`, and the exact closed transient `request`. The request has
exactly `schema_version`, `executable`, `arguments`, and `cwd` under ADR-122's
accepted request rules. CLI authority scope is the host-authored app-home scope;
HTTP authority scope is the verified bearer scope.

The plan is committed as follows:

1. Generate exactly 32 CSPRNG bytes.
2. Return them once as canonical unpadded RFC 4648 base64url: exactly 43 ASCII
   characters matching `[A-Za-z0-9_-]`.
3. Encode the closed plan envelope with `branespace.canonical_json.v1`.
4. Compute HMAC-SHA-256 with the decoded token bytes as key and the canonical
   plan bytes as message.
5. Encode the result as `hmac-sha256:` plus 64 lowercase hexadecimal digits.

Strict token decoding requires the URL-safe alphabet, exactly 32 decoded
bytes, and decode/re-encode equality. MAC comparison uses constant-time byte
comparison. The token is representable only by one transient sensitive prepare
result/HTTP response field and the matching transient controlling-terminal
approval packet field; both are representation- and log-redacted. It is not
representable by durable, inspection, event, provider, generic-invocation, or
error DTOs and is never persisted, hashed separately, logged, traced, emitted
as an event, placed in a URL or process argument, accepted as an
Idempotency-Key, or supplied to a provider. Only the HMAC plan commitment is
durable. Neither it nor the token is authority without an exact live
challenge, presenter approval, binding, and atomic consumption.

Executable, arguments, cwd, stdout, and stderr are never durably hashed by
another mechanism. The HTTP idempotency digest covers only content-free
scope/binding/schema metadata and the HMAC commitment.

The human-facing fingerprint is the first 16 hexadecimal digits following the
`hmac-sha256:` prefix. It is a display checksum, not authority.

### Fixed controlling-TTY vector

This vector uses token bytes `00` through `1f`. Their canonical token is:

```text
AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8
```

The exact canonical plan bytes are:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"computer.execute.plan_commitment.hmac_sha256.v1","plan":{"actor_id":"local.node.operator","approval_method":"computer.execute.approval.controlling_tty_exact_phrase.v1","authority_scope":"app_home:/tmp/brane","binding_digest":"sha256:6666666666666666666666666666666666666666666666666666666666666666","challenge_id":"00000000-0000-4000-8000-000000000001","command_name":"kernel.computer_executions.execute_supervised","command_origin":"local.cli","expires_at":"2026-07-22T12:05:00Z","host_generation_id":"00000000-0000-4000-8000-000000000002","issued_at":"2026-07-22T12:00:00Z","limits_digest":"sha256:2222222222222222222222222222222222222222222222222222222222222222","policy_digest":"sha256:3333333333333333333333333333333333333333333333333333333333333333","presenter_id":"computer.execute.presenter.local_cli_controlling_tty.v1","profile_id":"computer.execute.direct_supervised.v1","request":{"arguments":["%s","hello"],"cwd":"/tmp","executable":"/bin/printf","schema_version":1},"request_schema_id":"computer.execute.request.trusted_host.v1","resource_reference":"00000000-0000-4000-8000-000000000005","schema_id":"computer.execute.plan.direct_supervised.v1","warning_id":"computer.execute.warning.trusted_host.v1"}}
```

The exact result and presenter phrase are:

```text
plan commitment  hmac-sha256:c2445d3a30cca3f9f8eed74c30e6bab26060a160a9d7c2ff4ecc72dfe9011221
fingerprint      c2445d3a30cca3f9
approval phrase  execute c2445d3a30cca3f9
```

This is a direct `local.cli` presenter vector. It does not claim that HTTP can
self-approve, and the repeated fixture digests are vector inputs rather than
claims about a real binding.

## 6. Durable Challenge And Presenter

`computer.execute.supervised_challenge.v1` is a durable one-use state machine:

```text
prepared -> approved -> consumed
prepared -> expired | invalidated
approved -> expired | invalidated
```

There is no transition out of `consumed`, `expired`, or `invalidated` and no
transition back to `prepared`. The record stores exactly the fields enumerated
by its closed schema in Section 4.1—no more and no fewer. It stores no raw plan,
request, token, token hash, output, exception, or reusable authority.

Preparation creates only bounded SQLite operational challenge state; approval
likewise changes only that state, and neither phase is a canonical event. A
packet is structurally parsed and its challenge identity, token MAC,
resource reference, and request are verified before it can access mutable
challenge state; malformed, MAC-mismatched, or unidentified packets therefore
leave state unchanged. Every exact identified challenge access then first
compares one host UTC instant with `expires_at`. When `now >= expires_at`, one
atomic compare-and-set changes `prepared` or `approved` to `expired`, sets
`state_changed_at=now` and `invalidation_code=expired`, and the requested
action is denied.

One preparation transaction then:

1. expires every stale active challenge as above;
2. authoritatively checks the canonical intent/terminal evidence for the
   requested `physical_resource_lock_id` and denies with
   `resource_quarantined` when one intent lacks one proven matching terminal;
   this check runs in the same transaction before inspecting or changing an
   active challenge tuple, so denial preserves any non-stale `prepared` or
   `approved` row;
3. checks `(authority_scope, physical_resource_lock_id)`;
4. denies if that tuple already has an `approved` challenge;
5. atomically invalidates an older `prepared` challenge for that tuple with
   code `replaced` and `state_changed_at=now`;
6. fails closed if 256 database-wide `prepared` or `approved` challenges remain
   before insertion; and
7. inserts exactly one new `prepared` row.

A partial unique constraint permits at most one active challenge for that
tuple. If preparation commit or exact fresh readback is uncertain, no usable
token or challenge is returned. A token lost after the one response is not
recoverable; the challenge expires or is invalidated.

Every `expired` and `invalidated` row is retained for at least 24 hours; after
that minimum, an unreferenced row may be pruned opportunistically on challenge
access. A `consumed` row remains while either its authority or operation
exists—whichever is longer—and never for less than its related HTTP
idempotency row. Retention creates no worker, scheduler, or new canonical
ledger.

The only presenter is
`computer.execute.presenter.local_cli_controlling_tty.v1`.
`computer.execute.warning.trusted_host.v1` means exactly this ASCII text:

```text
WARNING: This command will run with your current user account on this trusted host. It can read, change, or delete files and use the network. Branespace does not isolate it or guarantee that child processes or side effects stop. Review every field before approving.
```

The presenter renders that warning, executable, cwd, and every indexed
argument as separate fields, never as a shell command string. Its exact
ASCII-only renderer emits the field label or `argument[N]`, ` = `, and one
quoted JSON-like string. It applies no Unicode normalization. Unicode scalars
U+0020 through U+007E other than quote and backslash are emitted literally;
quote and backslash are emitted as `\"` and `\\`. Every other scalar through
U+FFFF is emitted as uppercase `\uXXXX`. A supplementary scalar is encoded as
its exact UTF-16 high-surrogate then low-surrogate pair, each in uppercase
`\uXXXX` form. No other short escape or non-ASCII output is permitted.
An input containing an unpaired surrogate code point is invalid before
presentation rather than being rendered as if it were a Unicode scalar.

The presenter opens and verifies one local controlling terminal for both
display and input; redirected stdin/stdout, a pipe, noninteractive mode, or
absence of a controlling terminal denies approval.

The packet parser requires one exact canonical JSON object and rejects any
already buffered bytes after its terminating line before rendering. After
displaying the exact reconstructed plan, the presenter reads one new line
exactly:

```text
execute <fingerprint>
```

There is no `--yes`, environment-variable confirmation, browser Boolean,
HTTP confirmation field, token in argv, prefix match, case folding, or
whitespace normalization. An exact identified challenge packet has a known
challenge row, an exact token MAC and reconstructed plan, and matching
resource/request fields. For that packet, a wrong approval phrase atomically
changes `prepared` to `invalidated` with code `presenter_denied`. The exact
phrase conditionally changes `prepared` to `approved`. Inability to establish
the controlling TTY before acceptance, or a malformed, MAC-mismatched, or
unidentified packet, leaves challenge state unchanged. Concurrent or repeated
approval loses the compare-and-set and cannot create another authority.

Approval checks equality with the durable challenge's generation, binding,
policy, limits, and warning snapshot but does not live-resolve another
process's mounted generation or generation-local resource reference. The
original mounted execute process performs that live re-resolution. A terminal
expired/invalidated/consumed state never revives even if a later digest equals
an older value, and mounted generation ids are never reused.

## 7. Exact Admission And Effect Ordering

Execution submits exactly one
`computer.execute.challenge_packet.direct_supervised.v1`. The service
reconstructs the exact plan and verifies its MAC against an `approved` or
already `consumed` durable challenge. HTTP first uses
only the authenticated closed packet, verified MAC, durable challenge/binding
metadata, and exact idempotency scope to classify an existing row. A matching
duplicate or conflict returns bounded metadata without mounting, resolving, or
dispatching. An already consumed challenge can proceed only through that
duplicate classification.

Only an absent/new HTTP key path, or CLI, requires `approved` and prepares a
fresh resolution of the same mounted generation, runtime sidecar, artifact,
contract, descriptor revision, principal, policy, limits, and callable
supervisor proxy. Exact identity drift atomically changes `approved` to
`invalidated` before denial, using the first applicable code in this order:
`generation_changed`, `binding_changed`, `policy_changed`, then
`limits_changed`. Operational unavailability without identity drift leaves the
approved challenge unchanged until expiry. Quarantine or any fallback denies a
new attempt before provider work. This v1 profile has no independently mutable
supervised-authority revocation state.

Supervisor discovery before T1 is readiness only. A restarted supervisor may
satisfy fresh pre-T1 resolution only when provider, artifact, contract,
resource, and binding remain exactly identical. T1 freezes the exact proxy and
worker generation in process-local operation state. After T1, another worker
cannot substitute; proxy/worker loss or drift is `outcome_unknown` with no
retry. Worker generation is never a plan, authority, durable binding, event, or
database input.

One transaction in the selected Core store then does all applicable work. For HTTP it first
reserves or classifies idempotency. Only `reserved` continues to the remaining
steps; a matching duplicate returns bounded duplicate metadata without trying
to consume the already consumed challenge, and a conflict denies:

```text
reserve/classify HTTP idempotency when and only when origin is local.http
approved challenge -> consumed, only after reserved or for CLI
create one supervised-authority record and its metadata-only digest
append one kernel.computer.execution.intent_recorded event containing the
  full exact binding, policy, and limits records plus bounded metadata only
create the intent operation referencing that event and atomically reserve
  its alias-collapsed physical resource in the shared reservation namespace
```

The operation id is host-generated before the transaction, so the intent can
name it. The selected event store allocates and returns the intent event id
inside T1; the subsequent operation row references that id. A resource-lock
conflict rolls back the intent event and every other T1 write; the generic
event store requires no changed allocation protocol.

The transaction is followed by an exact fresh readback of every row and event
needed to prove the pre-effect state. A proven rollback returns unavailable
and makes no provider call. Commit, rollback, or readback uncertainty returns
`outcome_unknown`, makes no provider call, never returns the challenge to an
earlier state, and retains conservative quarantine wherever the transaction
may have committed.

Only a proven pre-effect readback permits exactly one callback entry, outside
all Core database transactions. There is no provider fallback or automatic
retry. A provider exception, worker/IPC loss, invalid response, dispatch
ambiguity, or cancellation-observation ambiguity yields `outcome_unknown`,
discards transient output, appends no terminal fact, leaves HTTP idempotency
in progress, and quarantines the physical resource.

For one structurally and semantically valid known response, one transaction
appends `kernel.computer.execution.terminal_recorded`, finalizes the operation
and HTTP idempotency when applicable, and releases the resource. It is followed
by exact fresh readback before transient response bytes may be disclosed.
Terminal persistence or readback uncertainty returns `outcome_unknown`,
discards the response, performs no second terminal attempt, and retains a
conservative in-process quarantine. The service never attempts a terminal
fact when provider outcome is uncertain and never claims an unconfirmed
terminal write.

## 8. Durable Facts And Quarantine

The event source is exactly `kernel.computer.execution`. Its only accepted
event types are:

```text
kernel.computer.execution.intent_recorded
kernel.computer.execution.terminal_recorded
```

Challenge preparation/approval and quarantine/reservation are bounded Core
operational state, not additional event truth. The intent is the first
canonical execution fact; an intent without a proven terminal is itself the
durable quarantine authority.

Events and records contain bounded identity, digest, timing, count, state, and
known outcome metadata only. They contain no executable, argument, cwd,
stdout, stderr, token, environment, file content, provider exception, PID,
callable, source path, or secret.

An intent without one proven matching terminal is authoritative quarantine for
its physical-resource lock id. Startup reconstructs that state before making
any alias ready. A provider alias, new challenge, different idempotency key,
descriptor revision, plugin restart, or Core restart cannot bypass it.
Quarantine is durable safety state, not the 24-hour HTTP idempotency registry.
This profile defines no user operation that clears or guesses an unknown
outcome; resolution remains a later separately authorized contract.

## 9. Provider Callback Membrane

The host invokes the selected computer-specific callback with only:

```text
validated computer.execute.request.trusted_host.v1
host operation id
absolute monotonic deadline
sealed immutable execution limits
operation-affine revocable cancellation probe
```

It receives no binding internals, provider selector, authority/challenge
token, HMAC key, plan, database, event appender, runtime registry, permission
service, generic capability invoker, secret store, service locator, HTTP/CLI
object, or another plugin callback. The host validates the response against
the exact bound package before accepting it.

The cancellation probe cannot create a public cancellation endpoint or prove
cleanup. Host shutdown or a disconnected synchronous surface may set it, but
neither condition permits redispatch. The provider still makes only ADR-122's
bounded direct-process observations and no containment claim.

## 10. CLI And HTTP Surfaces

The CLI exposes:

```text
computer-resources list
computer-executions execute
computer-executions approve
computer-executions show <operation_id>
```

`execute` uses the same prepare, presenter approval, consume, and execution
service in one local flow. `approve` is the out-of-band presenter for an
HTTP-prepared challenge. It accepts no plan or token flag, stdin, file, or
environment input. It opens one foreground controlling terminal, disables
echo, and reads one bounded canonical JSON approval packet pasted there. The
packet is exactly
`computer.execute.challenge_packet.direct_supervised.v1`: `schema_id`,
`challenge_id`, `challenge_token`, `resource_reference`, and the exact
`request`. Unknown fields reject it. The
presenter reconstructs and recomputes the HMAC, matches the durable challenge,
then displays executable, cwd, and every argument itself with echo restored and
reads the exact `execute <fingerprint>` phrase from that same terminal. It
cannot retrieve raw request content or a live runtime reference from the
database and does not live-resolve the HTTP server generation. Direct CLI
execute may retain its newly prepared token only in process memory, but still
reads the approval phrase from the controlling terminal. CLI uses no
idempotency key or registry row. `show` is metadata-only and never replays
stdout or stderr.

Authenticated HTTP exposes only:

```text
GET  /api/v1/computer-resources
POST /api/v1/computer-execution-challenges
POST /api/v1/computer-executions
GET  /api/v1/computer-executions/{operation_id}
```

There is no HTTP approval route. HTTP authenticates ADR-040 bearer authority
before parsing the raw body, uses a bounded manual decoder and closed schemas,
and supplies `local.http`; payloads cannot select origin, actor, presenter,
provider, authority, risk, policy, limits, trust, containment, or runtime.
Challenge preparation accepts exactly
`computer.execute.prepare_request.direct_supervised.v1` and returns exactly
`computer.execute.prepare_result.direct_supervised.v1`, including the one
transient token, exact plan, commitment, and fingerprint. HTTP execution
accepts the same exact `computer.execute.challenge_packet.direct_supervised.v1`
that is pasted to the controlling-terminal presenter; there is no second
approval or execute packet shape. Raw HTTP `confirmed`, `approved`, `approval`,
or presenter fields are unknown fields and rejected. Execution succeeds only
after the out-of-band `local.cli` controlling-TTY presenter durably approved
the exact challenge. Every such response and error uses `Cache-Control:
no-store`.

Only HTTP execute uses idempotency; specifically,
`POST /api/v1/computer-executions` requires `Idempotency-Key`. Its scope
binds command, `local.http`, HTTP authority scope, direct profile, challenge,
binding, request schema, and plan commitment. The binding digest transitively
commits the exact provider; no separate provider field is required. Its digest
contains no raw request. Only the first reserved attempt may reach execution;
same-key duplicates return bounded metadata only, and a different key cannot
bypass consumed authority or quarantine. No duplicate replays stdout or
stderr. All computer-operation responses and errors use
`Cache-Control: no-store` and fixed non-echoing errors.

Both adapters call the same transport-neutral application service. Client
disconnect, broken output, task cancellation, or response serialization
failure never reinvokes the provider.

The authenticated operation GET and CLI `show` call
`kernel.computer_executions.inspect`. They return exactly one
`computer.execute.operation_inspection.v1`, reconstructing the full bounded
binding/policy/limits provenance from event-ledger truth and its projections.
Provider/plugin metadata is visible only in this authenticated operation
inspection, never in safe resource listing. They never return the plan,
request, token, provider response, stdout, stderr, exception, or idempotency
key, and every HTTP inspection response uses `Cache-Control: no-store`.

## 11. Result States

`computer.execute.direct_result.v1` has the closed host states:

```text
command_denied
unavailable
challenge_required
challenge_expired
approval_denied
duplicate_in_progress
duplicate_completed
idempotency_conflict
resource_quarantined
outcome_unknown
succeeded
```

The closed result contains exactly `schema_id`, `state`, nullable
`challenge_id`, nullable `operation_id`, nullable bounded `reason_code`,
Boolean `resource_quarantined`, nullable `duplicate_state`, and nullable
`provider_response`. `duplicate_state` is `in_progress` only for
`duplicate_in_progress`, `completed` only for `duplicate_completed`, and null
otherwise. `provider_response` is present only for the first live `succeeded`
result and is the exact validated transient ADR-122 response. `succeeded`,
`outcome_unknown`, quarantine, and duplicate states require an operation id;
preparation/admission failures may omit it. No failure or duplicate can carry
a provider response.

`resource_quarantined=true` exactly for `duplicate_in_progress`,
`resource_quarantined`, and `outcome_unknown`, whose operation has or may have
the authoritative intent-without-terminal prefix from Section 8. It is false
for every other result state; `duplicate_completed` and `succeeded` have a
valid terminal, while pre-admission states create no intent.

`reason_code` is null or an exact built-in, unpadded lowercase code matching
`^[a-z][a-z0-9_]{0,63}$`. It is bounded diagnostic metadata only and never
changes authority, admission, state transitions, or control flow. An unknown
internal error collapses to one fixed safe code rather than exposing exception
or provider text.

Only `succeeded` on the first live attempt may carry the validated transient
provider response. Duplicate and failure results are metadata-only. Provider
failure detail, exceptions, raw persistence errors, worker detail, paths, and
request/output content are never returned or persisted.

## 12. Required Conformance

Coverage must prove closed descriptor/binding/plan/record schemas, the fixed
HMAC vector, token non-persistence and non-logging, exact terminal escaping,
controlling-TTY refusal, exact phrase matching, challenge expiry and every
state transition, concurrent approval/consumption, and origin/presenter drift.

Presenter vectors must assert the exact warning text byte-for-byte and the
ASCII-only renderer byte-for-byte: literal printable ASCII, escaped quote and
backslash, uppercase `\uXXXX` for every other BMP scalar, exact uppercase
UTF-16 surrogate pairs for supplementary scalars, rejection of lone
surrogates, and no normalization. At minimum, they pin U+00E9 to `\u00E9`,
U+1F600 to `\uD83D\uDE00`, and distinguish U+00E9 from the unnormalized
U+0065 U+0301 sequence. The prepare request, challenge packet, and
prepare result must reject unknown fields and coercion, observe their canonical
byte bounds, redact the token in every representation and log, use `no-store`
over HTTP, and prove that the same exact challenge packet drives HTTP execute
and controlling-terminal approval.

Durability tests must prove T1 atomically records the complete closed binding,
policy, and limits values in the intent event without creating a fourth
binding table; the operation projection references that event. Operation
inspection must recompute every digest and cross-check every authority,
challenge, operation, intent, quarantine, physical-lock, binding, policy, and
limits identifier while exposing no request or output content. Terminal tests
must exercise every exact field and cross-field nullability rule.

Challenge tests must prove access-time atomic expiry for both active states,
prepared replacement with code `replaced`, refusal to replace an approved
challenge, authoritative same-transaction quarantine denial before active
tuple replacement, preservation of a non-stale active row on that denial, the
database-wide and tuple active limits, `presenter_denied` only for an exact
identified packet with the wrong phrase, and unchanged state for TTY
establishment failure or malformed, MAC-bad, or unidentified packets.
They must prove generation/binding/policy/limits drift irreversibly invalidates
approved authority, operational unavailability alone leaves it approved until
expiry, equal later digests never revive it, and retention/pruning obeys the
24-hour and related-idempotency lower bounds without a worker or scheduler.

It must also prove provider-alias collapse, restart reconstruction from an
intent-only prefix, quarantine resistance to new challenges and idempotency
keys, same-generation and exact-binding revalidation, one callback entry,
zero callbacks on every pre-effect failure or uncertainty, no terminal on
provider uncertainty, response disposal on terminal uncertainty, and no
content leakage through database rows, events, idempotency, inspection, logs,
errors, or duplicate responses.

Supervisor tests must prove that readiness resolution before T1 can use a
restarted worker only under identical provider/artifact/contract/resource/
binding identity, that T1 freezes one exact proxy and worker generation only in
process memory, and that any post-T1 proxy loss, worker loss, or identity drift
is `outcome_unknown` without substitution or retry. Worker generation must
never appear in a plan, authority, durable binding, event, or database record.

CLI/HTTP parity tests use the same service and plan commitment. HTTP tests
authenticate before oversized/malformed body handling, reject self-approval,
require idempotency only on execute, preserve no-store headers, and prove
disconnects cannot redispatch. Native provider tests remain platform-specific.

## 13. Dedicated Provider Supervisor Registration Gate

A trusted-host execution callback is not eligible for registration merely
because provider-private subprocess tests pass. Registration additionally
requires a dedicated, single-purpose provider supervisor process for the exact
activated provider artifact. The supervisor loads only that verified staged
artifact and computer callback, performs no unrelated runtime work, owns and
reaps only its exact payload children, and has no competing `waitpid(-1)` or
other child reaper in its process.

The supervisor transport and framing remain private, host-owned, and
unversioned in this profile; they are not a plugin-to-plugin or public contract.
This section freezes the registration gate and observable certainty rules, not
an IPC schema providers may depend on.

The proxy becomes callable only after a bounded handshake fixes supervisor
protocol, provider/plugin identity, manifest and runtime artifact revisions,
contract sidecar, resource revision, and worker generation for the current
process. Before T1 this proves readiness only, and a restarted worker may be
used only when the exact provider, artifact, contract, resource, and binding
identities are unchanged. T1 freezes that exact proxy and worker generation in
process-local operation state; neither worker generation nor proxy identity is
a plan, authority, durable binding, event, or database input. After T1 no
worker may substitute. Worker crash, pipe loss, malformed frame, handshake
drift, parent loss, or teardown uncertainty is operation uncertainty, never a
retry.

Worker completion is known only when the sole host custody object obtains
operating-system termination evidence for the exact direct child. On POSIX,
that means an exact-PID wait returns the expected PID and raw wait status;
`Popen` convenience lifecycle state is non-authoritative. `ECHILD`,
`ChildProcessError`, or an impossible returned identity is custody loss:
unavailable before T1 and `outcome_unknown` after freeze. Custody loss can
never authorize replacement or synthesize exit zero. A non-`ECHILD` wait or
signal failure does not authorize forgetting a potentially live child;
cleanup ownership remains retryable. Other platforms require equivalent exact
process-handle termination evidence.

The supervisor observes parent-channel closure, performs its bounded
provider-private cancellation/cleanup attempt, and exits; this still makes no
claim about detached descendants or hostile-plugin containment.

Conformance must include supervisor crash at every launch/response phase,
parent death, malformed/truncated/duplicate frames, exact artifact loading,
competing-reaper rejection, direct-child custody, bounded teardown, and native
descendant races. Until this mechanism and its exact tests pass, the provider
may expose no execution handler. A safe descriptor resolver alone is not
execution readiness.
