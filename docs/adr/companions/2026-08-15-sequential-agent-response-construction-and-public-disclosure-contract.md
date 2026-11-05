# Sequential Agent Response Construction And Public Disclosure Contract

Date: 2026-08-15

Status: Accepted normative companion to ADR-125

Authority: This document inherits ADR-125's Accepted status and only its scope.

Governing ADR: ADR-125. No other ADR incorporates this file.

## 1. Scope And Precedence

This document fixes the mechanical contract for ADR-125's optional constructed
disclosure of the first live successful result of
`agent.run.sequential.trusted_host.v1`.

The ADR-123 companion remains exact and unchanged. An operation without an
explicit response-construction selection uses every ADR-123 v1 identity,
schema, byte representation, transition, presenter rule, CLI result, HTTP
request digest, and idempotency rule byte for byte. A selected operation uses
only the v2 family below. A v1 object cannot contain a v2 object, a v2 object
cannot contain a v1 form of a changed enclosing DTO, and neither family is a
downgrade or fallback for the other.

Unless this document replaces a field or rule, the corresponding ADR-123
validation, bound, cross-field invariant, authority check, lifecycle rule,
presenter rule, and sanitized failure behavior is reused unchanged. Every
object introduced here is closed. Unknown or missing fields, coercion,
non-canonical UUIDs, unsupported enums, lone surrogates, non-UTC timestamps,
and values beyond the named bounds reject.

This companion allocates no second agent profile, provider, configuration
store, generic dispatcher, replay channel, content store, transport-delivery
guarantee, release coordinate, or production eligibility.

## 2. Exact Identities

### 2.1 Construction operation

```text
selection                       agent.run.sequential.response_construction_selection.v1
selection digest                agent.run.sequential.response_construction_selection_digest.v1
explicit profile                agent.run.sequential.response_construction.explicit.v1
profile revision digest         agent.run.sequential.response_construction_profile_revision.v1
display                         agent.run.sequential.response_construction_display.v1
display digest                  agent.run.sequential.response_construction_display_digest.v1
source adapter                  agent.run.sequential.response_source.v1
source-result commitment        agent.run.sequential.response_source_result_commitment.v1
construction port               agent.run.sequential.response.before_disclosure.v1
subject                         agent.run.sequential.public_text_subject.v1
final host gate                 agent.run.sequential.public_response_gate.v1
sink/result contract            agent.run.sequential.public_response_disclosure.v1
CLI sink adapter                agent.run.sequential.public_response_sink.local_cli.v1
HTTP sink adapter               agent.run.sequential.public_response_sink.local_http.v1
configuration digest            agent.run.sequential.response.transform.configuration_digest.public_text.v1
host-role revision              agent.run.sequential.response_construction.host_role_revision.v1
construction authority         agent.run.sequential.response_construction.authority.v1
```

### 2.2 Exact ADR-117 operator package

```text
steward                         ai.branespace.core.agent_runtime
capability                      agent.run.sequential.response.transform
contract                        agent.run.sequential.response.transform.public_text.v1
semantic profile                agent.run.sequential.response.transform.semantics.public_text.v1
request schema                  agent.run.sequential.response.transform.request.public_text.v1
response schema                 agent.run.sequential.response.transform.response.public_text.v1
handler shape                   immutable_subject_transform.v1
```

### 2.3 Selected v2 ceremony and result family

```text
prepare request                 agent.run.prepare_request.sequential_trusted_host.v2
displayed plan                  agent.run.plan.sequential_trusted_host.v2
challenge packet                agent.run.challenge_packet.sequential_trusted_host.v2
prepare result                  agent.run.prepare_result.sequential_trusted_host.v2
supervised challenge            agent.run.supervised_challenge.sequential_trusted_host.v2
approval decision               agent.run.approval_decision.sequential_trusted_host.v2
warning                         agent.run.warning.trusted_host_delegation.v2
plan commitment                 agent.run.plan_commitment.hmac_sha256.v2
HTTP start digest               agent.run.http_start_request_digest.sequential.v2
command result                  agent.run.sequential.command_result.v2
```

The unchanged execution profile is
`agent.run.sequential.trusted_host.v1`. The v1 approval-decision result, CLI and
Web presenters, approval methods, Web presenter proof, canonical JSON protocol,
public source response, computer-output-flow identity, cancellation request,
and inspection contracts are reused exactly. In particular:

```text
agent.run.approval_decision_result.v1
agent.run.approval.controlling_tty_exact_phrase.v1
agent.run.approval.local_web_shell_explicit_action.v1
agent.run.web_shell_presenter_proof.v1
agent.run.sequential.response.v1
computer.output_to_agent_bound_model_and_local_operator.v1
```

The versioned source-adapter, gate, sink-contract, and sink-adapter identities
above are exact operation roles. Section 2.4 supplies their ADR-124 contract
digests and adapter revisions. V1 allocates no separately selectable source,
gate, or sink capability package or package digest; the host owns and binds
these identities directly.

### 2.4 Internal host-role revision and authority

The operation-specific host roles are one fixed internal suite whose exact
canonical envelope and digest appear in Section 11.1. That suite digest is the
ADR-124 `contract_digest` for the source, port, subject, gate, sink, and
construction-authority contract identities. It is also the `adapter_revision`
for the source, gate, CLI sink, and HTTP sink adapters and the
`initiator_revision` for the exact host initiator `local.node.operator`.

The port's transform-protocol identity instead retains the exact ADR-117
operator package digest in Section 3.3. Sharing one host-role suite revision
does not collapse roles: every contract keeps its distinct contract id, every
adapter keeps its distinct adapter id, and all source, port, subject, gate,
sink, and authority joins remain separate and exact.

The source role also seals
`source_result_commitment_protocol=agent.run.sequential.response_source_result_commitment.v1`.
The source contract digest and source adapter revision therefore bind the
private source-result algorithm rather than merely naming its response schema.

Every ADR-124 initiator, source, stage-reveal, gate, and sink
`ConstructionAuthorityBinding` uses the construction-authority contract id and
host-role suite digest. Its `scope_commitment`, and the sink's private
`destination_scope_commitment`, are both the exact outer
`SequentialAgentRunAuthorityScope.digest` under
`agent.run.sequential.authority_scope_digest.v1`. The `local.cli` and
`local.http` origins select only their respective fixed sink adapters.

These values are fixed internal custody material. They are not public request
fields, selectors, catalog entries, capability packages, grants, permission
tokens, or bearer authority; they add no generic ADR-124 grammar.

## 3. Closed Selection, Subject, And Package

### 3.1 Explicit selection and fixed profile

`agent.run.sequential.response_construction_selection.v1` contains exactly:

```text
schema_id, schema_version: 1
operator_provider_ids: ordered array of 0..32 exact provider ids
```

Each provider id uses ADR-117's lowercase dotted identifier grammar and
255-byte limit. Array order is semantic and is retained exactly. Repeated ids
are permitted; each occurrence is one distinct required ordinal. This is the
only caller-selected construction value. Every plugin, package, digest, risk,
handler, authority, location, effect, configuration, gate, and sink field is
host-derived. The value is binding input under ADR-097, not a stored profile.
At the operation union boundary, an absent selection chooses the byte-exact v1
path. A present selection must be this object: `null` rejects, while an explicit
empty array selects the zero-stage v2 path.

The selection digest envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol: agent.run.sequential.response_construction_selection_digest.v1
selection: exact closed selection
```

The fixed profile revision envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol: agent.run.sequential.response_construction_profile_revision.v1
profile:
  profile_id: agent.run.sequential.response_construction.explicit.v1
  construction_port_id: agent.run.sequential.response.before_disclosure.v1
  subject_id: agent.run.sequential.public_text_subject.v1
  operator_contract_id: agent.run.sequential.response.transform.public_text.v1
  stage_cardinality: {minimum: 0, maximum: 32}
  stage_order: selection_order
  stage_requirement: required
  configuration: {}
  gate_id: agent.run.sequential.public_response_gate.v1
  sink_contract_id: agent.run.sequential.public_response_disclosure.v1
  failure_policy: withhold
  fallback_policy: none
  retry_policy: none
```

Its exact revision is:

```text
sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596
```

Both digests use `sha256:` plus lowercase SHA-256 of the canonical envelope.
A selection changes the operation plan and display, never this fixed profile
revision.

### 3.2 Public-text subject

The canonical JSON representation of
`agent.run.sequential.public_text_subject.v1` contains exactly:

```text
schema_version: 1
blocks: ordered array of 0..4096 exact text blocks
```

Each block contains exactly `type=text` and a non-empty Unicode-scalar `text`.
Zero blocks is the sole empty-candidate representation. The entire canonical
subject is at most 1,048,576 UTF-8 bytes. This bound is checked at X0 and every
Xi; values are never truncated or normalized.

The source adapter maps the exact ordered `output` tuple of the strictly
validated, unchanged `agent.run.sequential.response.v1` into X0's `blocks` and
copies no other field. Operators receive this post-terminal host candidate,
never an ADR-122 computer response or callback.

The operator request and response instances have exactly the subject shape
above. Their distinct ADR-117 schema identities are carried by the invocation
contract rather than as caller-supplied instance fields. They contain no
configuration, authority, provider, stage, callback, continuation, gate, sink,
or metadata field.

### 3.3 Exact operator schemas and semantics

The declared request and response schema object is exactly the following for
both schema roles:

```json
{"additionalProperties":false,"properties":{"blocks":{"items":{"additionalProperties":false,"properties":{"text":{"minLength":1,"type":"string"},"type":{"const":"text","type":"string"}},"required":["type","text"],"type":"object"},"maxItems":4096,"type":"array"},"schema_version":{"const":1,"type":"integer"}},"required":["schema_version","blocks"],"type":"object"}
```

The complete semantic-profile document is the following Unicode-scalar text,
with LF line endings and no trailing LF:

```text
# agent.run.sequential.response.transform.semantics.public_text.v1

- Effect: synchronously replace one immutable `agent.run.sequential.public_text_subject.v1` candidate with one independently validated value of that same subject contract.
- Cardinality: one host-selected provider is invoked once for one required stage; it receives only the current subject and returns only its replacement.
- Configuration: the first contract has fixed empty configuration outside the request and response; no caller or provider field can alter it.
- Authority: the contract grants receipt of the current subject and return of a replacement only. It grants no callback, continuation, routing, provider selection, model, Memory, network, computer, filesystem, secret, storage, or other nested effect.
- Custody: input and output are transient operation custody. The provider cannot persist through the contract, select a successor, gate or sink, mutate producer truth, or release content.
- Failure: exception, invalid output, identity or authority drift, custody loss, and uncertainty fail the required stage with no retry, fallback, substitution, partial result, or raw-input release.
- Runtime: execution is local, synchronous, trusted same-user code with `containment=none`; the protocol does not prevent ambient operating-system access outside it.
```

Its media type is exactly `text/markdown;charset=utf-8`. Both schemas use
exactly `branespace.closed_json_schema.v1`.

Under ADR-117's exact component and package envelopes, the literal digests are:

```text
semantic profile  sha256:422c56f5c3ca02a73402e67435112f0375b45a6747bec52e51b2c3abfd1ffcde
request schema    sha256:750f2b313471a0c8eb28576af2e55e73e49230c7d863e3aaaef5ca1dbb95e854
response schema   sha256:175d73f65fef7828582f320264a276a0c0a43dfa01f8438dcefb0f828d73fcbe
package           sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b
```

Compatibility with that package establishes eligibility only. The host still
selects and seals an exact active provider, package reference, ADR-118 sidecar,
handler, risk, authority, ordinal, and runtime generation.

`agent.run.sequential.response.transform` is construction-only. Every generic
capability CLI/HTTP invocation, preflight, and trace entry rejects this exact
capability name before catalog lookup, routing, provider selection, or content
handling after transport parsing sufficient to identify the capability. Only
ADR-124's dedicated host-initiated exact-provider path may call it.

### 3.4 Empty configuration

Every stage configuration is exactly `{}` and is not present in the operator
request or response. Its digest envelope contains exactly:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","configuration":{},"digest_protocol":"agent.run.sequential.response.transform.configuration_digest.public_text.v1"}
```

The exact digest is:

```text
sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7
```

## 4. Construction Display And Commitment

### 4.1 Closed display

`agent.run.sequential.response_construction_display.v1` contains exactly:

```text
schema_id, schema_version: 1
profile_id, profile_revision
selection: exact construction selection
selection_digest
source_adapter_id
source_response_schema_id
construction_port_id
subject_id
operator_capability_name
operator_contract_id, operator_contract_digest
operator_request_schema_id, operator_response_schema_id
stages: ordered array of 0..32 exact stage displays
execution_location: local_same_process
mediated_nested_effects: none
containment: none
purpose: Transform the current public response candidate before mandatory host disclosure gating.
gate_id
sink_contract_id
sink_adapter_id
command_result_schema_id
failure_policy: withhold
fallback_policy: none
retry_policy: none
```

Each stage display contains exactly:

```text
ordinal
provider_id, provider_plugin_id
capability_name, risk_class
activated_manifest_digest, runtime_artifact_revision
steward_plugin_id, contract_id, contract_digest
handler_shape
configuration_digest
```

The following correlations are mandatory:

- `profile_id`, profile revision, source, port, subject, capability, contract,
  request/response schemas, gate, sink contract, result schema, fixed facts,
  and configuration digest equal Sections 2 and 3 exactly.
- The stage count equals the selection count. Stage ordinals are consecutive
  `1..N`, and stage `i`'s provider id equals selection item `i`.
- Every stage's capability, steward, contract, contract digest, handler shape,
  and configuration digest equal the fixed package and configuration above.
- Provider id, provider plugin, capability, activated-manifest digest,
  runtime-artifact revision, steward, contract id, and contract digest equal
  the exact current ADR-118 sidecar. Risk and handler shape equal the joined
  current provider descriptor and mounted route. The caller cannot supply any
  of them.
- `local.cli` selects only the CLI sink adapter; `local.http` selects only the
  HTTP sink adapter. The sink adapter and outer plan origin must agree.

The outer v2 plan's unchanged actor, principal, authority scope, policy digest,
host generation, command origin, resource, and Run-binding fields, together
with the exact display participants above, are the complete content-free
binding context for source support, reveal, ordinary invocation, lifecycle,
gate, destination, and sink authority. Current authority is still revalidated
at every ADR-125 decision point; no undisplayed permission token or caller-
supplied authority value participates.

The display contains no response, X0/Xi, generation, disclosure, content hash,
path, callable, raw configuration, permission token, or secret.

### 4.2 Display digest

The display digest envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol: agent.run.sequential.response_construction_display_digest.v1
display: exact closed construction display
```

The digest is `sha256:` plus lowercase SHA-256 of the canonical envelope. The
display and digest are both present in the v2 plan and challenge; every read
recomputes equality. A digest is correlation and integrity material, never
authority.

## 5. V2 Preparation, Consent, And Challenge

### 5.1 Exact v2 DTO rule

For this section, “the v2 form of an ADR-123 object” means: take the exact v1
field set and validation rules named by the ADR-123 companion, replace its
`schema_id` with the v2 identity below, replace `schema_version=1` with `2`,
replace every changed nested DTO with its v2 form, and add only the fields
listed here. This rule is closed and recursive.

`agent.run.prepare_request.sequential_trusted_host.v2` is the v2 form of the
v1 prepare request plus exactly:

```text
response_construction_selection: exact selection
```

`agent.run.plan.sequential_trusted_host.v2` is the v2 form of the v1 displayed
plan plus exactly:

```text
response_construction: exact construction display
response_construction_display_digest
```

Its `warning_id` is the construction warning in Section 5.3. Its
`execution_profile`, request, provider bindings, Memory mode, computer policy,
computer-output-flow identity, presenter selection, and every other v1 field
remain unchanged.

`agent.run.challenge_packet.sequential_trusted_host.v2` is the v2 form of the
v1 packet and contains the exact v2 prepare request.

`agent.run.prepare_result.sequential_trusted_host.v2` is the v2 form of the v1
result and contains the exact v2 packet and plan plus the v2 plan commitment
and fingerprint.

`agent.run.approval_decision.sequential_trusted_host.v2` is the v2 form of the
v1 decision and contains the exact v2 packet. The unchanged v1 approval result
and Web presenter proof may report or approve the resulting v2 target because
their closed shapes do not change; their target commitment and fingerprint are
the v2 values.

No v2 prepare, packet, result, plan, approval, or start path accepts a v1 nested
form. The v1 path rejects every construction field.

### 5.2 Durable challenge

`agent.run.supervised_challenge.sequential_trusted_host.v2` is the v2 form of
the ADR-123 challenge and adds exactly:

```text
response_construction: exact content-free display
response_construction_display_digest
```

It uses the same states and transitions:

```text
prepared -> approved -> consumed
prepared -> expired | invalidated
approved -> expired | invalidated
```

It retains the v1 invalidation codes and adds only
`response_construction_changed`. Before approval and again before challenge
consumption, any mismatch in selection, display digest, fixed profile,
provider/plugin/package/sidecar/runtime/handler/risk, authority, gate, sink,
origin, or host generation leaves the challenge unchanged when validation is
non-mutating or atomically invalidates it with that code when currentness loss
is proven. Initial challenge commands validate their exact receipt inside one
admitted writer, then release it only after acknowledged commit and confirmed
cleanup. No routine post-commit challenge snapshot is required. Commit or cleanup
uncertainty is `outcome_unknown` and is never retried. A later challenge transition
does not erase a known winning receipt or authorize later consumption.

The durable challenge stores only content-free pre-X0 construction material.
It stores no source response, candidate, disclosure, response-derived digest,
generation or release commitment, challenge token, request content, or raw
configuration.

### 5.3 Exact warning and display

The warning identity means the exact concatenation of:

1. ADR-123's complete ASCII warning
   `agent.run.warning.trusted_host_delegation.v1`;
2. one ASCII space; and
3. the following ASCII text with no trailing whitespace:

```text
After a successful Run, the host will pass the transient response candidate through the displayed response operators in their displayed order before the mandatory host disclosure gate. Each operator receives the entire current candidate. These operators execute as trusted same-user code in the local host process with no containment; although this contract grants no nested effect authority, they may use ambient operating-system access outside it. Before a terminal release disposition, a denial, failure, invalid result, authority loss, or uncertainty releases no raw or last-good response and is not retried. The gate and operators do not guarantee detection, redaction, or safety. Review every operator, order, and final sink before approving.
```

Both trusted presenters use ADR-123's exact ASCII scalar renderer. In addition
to every v1 field, they display the warning; fixed profile and revision;
selection and selection digest; construction display digest; source, port,
subject, package, gate, sink contract and sink adapter; execution/effect/
containment facts; purpose; failure/fallback/retry policy; and every stage in
ordinal order with all stage-display fields. A zero-stage selection is
displayed explicitly as zero operators and still shows the mandatory gate and
sink.

The controlling-TTY phrase remains exactly `run <fingerprint>`. The Web proof
remains one-use and targets the exact v2 plan commitment and fingerprint. A
plugin UI, bearer, Boolean, old warning, v1 commitment, reordered display, or
cross-sink display cannot approve the selected operation.

## 6. HMAC And HTTP Start Digests

### 6.1 V2 plan commitment

The plan envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol: agent.run.plan_commitment.hmac_sha256.v2
plan: exact closed agent.run.plan.sequential_trusted_host.v2
```

Token generation, strict base64url decoding, HMAC-SHA-256, lowercase
`hmac-sha256:` representation, constant-time comparison, and the first-16-hex
fingerprint are exactly ADR-123's algorithm. The exact selection, resolved
stage order and identities, fixed configuration commitments, source, gate,
sink, destination, warning, and construction display digest therefore
participate in consent. The token and raw plan content retain ADR-123's
transient custody.

### 6.2 V2 HTTP start digest

The v2 HTTP start input contains exactly:

```text
command_origin: local.http
authority_scope
challenge_id, invocation_id
execution_profile: agent.run.sequential.trusted_host.v1
binding_digest
plan_commitment: exact v2 commitment
response_construction_display_digest
sink_adapter_id: agent.run.sequential.public_response_sink.local_http.v1
```

Its envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol: agent.run.http_start_request_digest.sequential.v2
start_request: exact closed input above
```

The digest is `sha256:` plus lowercase SHA-256 of the canonical envelope. The
Idempotency-Key remains lookup scope, never digest input. The start verifier
requires equality among packet selection, durable display, recomputed display
digest, v2 plan commitment, sink adapter, origin, challenge, invocation,
profile, and binding before it reserves or mutates anything.

No plan, display, start input, HMAC, durable row, or Branespace-owned event,
trace, inspection, or diagnostic contains X0/Xi, a disclosure, or a response-
derived subject, generation, release commitment, or hash.

## 7. Evaluation, Gate, And Disclosure

### 7.1 One-shot evaluation

Only the sole live ADR-123 invocation owner may create X0, after strict Run
success readback and the mandatory terminal observation-lane result. The
transient ADR-124 `ConstructionOperationId` is the exact canonical v2 displayed-
plan `invocation_id`, without a prefix. Each selected stage id is exactly
`stage:<ordinal>` for ordinal 1 through 32. It is plan-local; repeated provider
ids remain distinct by ordinal and neither provider nor invocation text is
copied into it.

After strict readback, the source reconstructs the exact closed
`AgentRunSequentialResponse` from its frozen payload and requires equality with
the retained private value. Its private source-result commitment is `sha256:`
plus lowercase SHA-256 of the canonical bytes of exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol: agent.run.sequential.response_source_result_commitment.v1
response: entire exact agent.run.sequential.response.v1 payload
```

The whole response, including Job, Run, Move, and output fields, participates;
the separate subject commitment binds X0. The transient ADR-124
`ConstructionExecutionId` is the response's exact canonical `run_id` only after
it equals the strict-readback Run id. Raw invocation and Run UUIDs remain
unprefixed because their exact wrapper types and construction commitment domains
already separate them and direct equality preserves lifecycle correlation.

These ids and the source-result commitment are non-exportable live custody, not
public or durable identities. The commitment never enters a plan, challenge,
row, event, trace, inspection, log, error, diagnostic, or representation and is
destroyed with the operation. The owner then:

1. revalidates the unchanged public response and derives exact X0;
2. for each ordinal, revalidates the exact plan-to-route, active artifact,
   mounted generation, handler, package, sidecar, risk, permission, reveal,
   privacy, locality, egress, and runtime-scope admission;
3. invokes that exact provider once with only Xi and validates exact Xi+1;
4. applies the mandatory host gate once to exact Xn, including X0 for zero
   stages; and
5. on `allow` only, creates one destination-bound release for the sealed sink.

Gate `deny`, and `approval_required` without a separately accepted one-use
approval contract, both withhold. This operation has no such later approval
contract or resume path. Gate failure, uncertainty, or any other result also
withholds under Section 7.2.

The allowed release remains live, non-exportable operation custody. It binds
the exact plan, construction execution, Xn, gate result, destination, and sink,
and permits one claim only. Any private content/generation/release commitments
used to maintain that live join are destroyed with custody and never enter the
plan, challenge, durable row, or Branespace-owned event, trace, inspection, or
log.

Each selected stage is required. There is no retry, fallback, substitution,
reordering, continuation, raw-X0 release, last-good release, optional stage,
approval resume, or operator-selected successor.

Construction admission and stop use the operation-scope registry's atomic
`accepting -> stopping` transition. It is stop's first state change. No handler
begins after stop wins; one admitted earlier may finish but cannot make release
eligible after custody or authority is lost. There is no Core deadline or
thread-cancellation guarantee.

### 7.2 Failure classification

The public classification is exact:

| Proven condition after Run success | Command state | Disclosure disposition |
| --- | --- | --- |
| Gate allows and the sink's terminal release rule succeeds | `succeeded` | `released` |
| Denial; known source/operator/gate/pre-claim failure; invalidity; drift; custody loss; or pre-sink uncertainty while release is proven unclaimed and the sink unopened | `disclosure_withheld` | `withheld` |
| A sink reports a known failure after its release claim and before another terminal destination disposition | `disclosure_failed` | `failed` |
| Before a terminal destination disposition, claim/CAS/readback or sink-open uncertainty | `outcome_unknown` | `outcome_unknown` |

All non-released rows contain no disclosure. None changes the already-successful
Run, Move, response, trace, or observation truth. Provider exception text,
candidate data, commitments, paths, callables, raw configuration, and
traceback locals never enter a public reason or Branespace-owned diagnostic,
trace, event, or log. Plugin logging, plugin finalization, interpreter
diagnostics, and malicious same-user behavior remain outside that guarantee.

### 7.3 Released disclosure

`agent.run.sequential.public_response_disclosure.v1` contains exactly:

```text
schema_id, schema_version: 1
blocks: exact final subject blocks
```

It contains no source-response id, lifecycle, provenance, provider, authority,
route, gate, or sink field. The blocks remain subject to the exact count,
scalar, non-empty-block, and source content-budget rules in Section 3.

## 8. V2 Command Result

`agent.run.sequential.command_result.v2` contains exactly:

```text
schema_id, schema_version: 2
state
lifecycle_present: Boolean
challenge_id: UUID | null
invocation_id: UUID | null
job_id: UUID | null
run_id: UUID | null
delegation_id: UUID | null
reason_code
duplicate_state: in_progress | completed | failed | null
resource_quarantined: Boolean
disclosure_disposition:
  not_applicable | released | withheld | failed | outcome_unknown | not_replayed
disclosure: agent.run.sequential.public_response_disclosure.v1 | null
observation_lane_state:
  disabled | in_progress | succeeded | failed |
  outcome_unknown | not_recorded | null
```

There is no `response` field. This is only the selected start-result family;
its closed states are:

```text
command_denied
unavailable
challenge_required
challenge_expired
approval_denied
duplicate_in_progress
duplicate_completed
duplicate_failed
idempotency_conflict
already_running
already_terminal
cancelled
failed
outcome_unknown
succeeded
disclosure_withheld
disclosure_failed
```

The separate cancellation command and inspection contracts remain v1;
`cancellation_in_progress` and `revision_conflict` reject under v2. All reused
v1 lifecycle, challenge-id, reason, duplicate, quarantine, and observation
correlations remain exact except for the response/disclosure changes below.

| State or condition | `disclosure_disposition` | Disclosure | Additional rule |
| --- | --- | --- | --- |
| `succeeded` | `released` | non-null | Strict successful Run and terminal observation lane; `reason_code=null`. |
| `disclosure_withheld` | `withheld` | null | Lifecycle present; strict successful Run and terminal observation lane; `reason_code=disclosure_withheld`. |
| `disclosure_failed` | `failed` | null | Lifecycle present; strict successful Run and terminal observation lane; `reason_code=disclosure_failed`. Result delivery is not promised. |
| `outcome_unknown` after strict Run success and entry into construction custody | `outcome_unknown` | null | Lifecycle present and terminal observation lane; `reason_code=outcome_unknown`. |
| `duplicate_in_progress`, `duplicate_completed`, `duplicate_failed`, `already_running`, or `already_terminal` | `not_replayed` | null | Metadata-only; never reconstruct or redisclose. |
| Any other permitted v2 state, including Run `failed` or `cancelled`, or `outcome_unknown` before strict Run success | `not_applicable` | null | Preserve the exact v1 non-response fields. |

Every grouped row retains ADR-123's exact lifecycle correlations. In
particular, `duplicate_completed` has a strict terminal lifecycle,
`duplicate_failed` has `lifecycle_present=false` and all lifecycle ids null
even when the fresh failure had lifecycle, and `duplicate_in_progress` carries
only the coherent lifecycle state already permitted by v1.

`disclosure` is non-null if and only if disposition is `released`. Empty final
content is a non-null disclosure with zero blocks. A duplicate-completed row
never carries the prior disclosure. Cancellation and inspection never recover
one.

The complete canonical command result is at most 4,194,304 UTF-8 bytes. It is
validated before a sink release claim and is never truncated.

## 9. CLI And HTTP Sink Contracts

### 9.1 CLI

The selected CLI path retains ADR-123's controlling-TTY preparation and
approval. It builds and validates the complete bounded canonical v2 bytes,
then the sole foreground coordinator revalidates current sink authority and
consumes its one process-local release claim in one indivisible step. It makes
one stdout handoff of that canonical object followed by LF. Exit status is zero
only when the exact succeeded result is fully written and flushed once; every
other selected-path outcome exits with status 1. Each diagnostic below is its
displayed ASCII text followed by exactly one LF.

Known withholding emits its content-free v2 result, writes exactly the
following diagnostic to stderr, and exits with status 1:

```text
Sequential agent response disclosure was withheld.
```

Preterminal `outcome_unknown` emits its content-free v2 result, writes exactly:

```text
Sequential agent response disclosure outcome is unknown.
```

and exits with status 1. A known stdout sink failure after the live claim is
`disclosure_failed`; an uncertain stdout outcome before a terminal disposition
is `outcome_unknown`. Neither attempts another stdout write or promises a
replacement result; stderr may make one best-effort write of exactly:

```text
Sequential agent response disclosure failed.
```

The live CLI claim is non-exportable and process-local. Process loss destroys
candidate custody. A new process cannot resume, reconstruct, or disclose it.

### 9.2 HTTP release and idempotency

Selected HTTP preparation, approval, and start use only the exact v2 DTOs.
Every response is bounded and `Cache-Control: no-store`. ADR-123's bearer,
Origin, body, key, collision, fresh-reservation, challenge-consumption,
lifecycle, and observation rules remain in force.

After strict Run success and observation readback, construction and gate, the
fresh owner performs exactly:

1. build and validate the complete immutable canonical v2 succeeded-result
   bytes in memory;
2. enter the same authority-scope serialization used by every mutation that
   can revoke this sink authority, revalidate authority there, and perform one
   compare-and-swap of the exact fresh row from `in_progress` directly to
   `completed`;
3. treat that terminal CAS as the durable destination-bound release claim;
4. strictly read back the exact completed row; and
5. make one attempt to hand the already-built exact bytes to the HTTP surface.

For a known Run failure or proven pre-claim withholding, the fresh owner
instead builds and validates the complete content-free v2 result, performs
ADR-123's one terminal compare-and-swap from the exact fresh `in_progress` row
to `failed`, strictly reads back that row, and then makes one HTTP-surface
handoff attempt. It never performs the `completed` release-claim CAS.

There is no separate last-check/consume pair, intermediate durable claim,
completed-row reopening, or database/socket atomicity claim. `completed` means
one dispatch was durably admitted, not that a client received bytes.
Post-readback handoff, disconnect, or socket failure leaves the row completed,
produces no replacement v2 result, and is never retried or redisclosed.

Fresh-row disposition is exact:

```text
terminal release-claim CAS strictly read completed  completed
failure-finalization CAS strictly read failed       failed
either terminal CAS or strict-readback uncertainty  in_progress
```

For CAS or strict-readback uncertainty, the row remains or is conservatively
treated as `in_progress`; no candidate, disclosure, or release bytes are handed
to the surface. The owner makes one bounded, no-store HTTP attempt to return
the content-free v2 `outcome_unknown` result under ADR-123's unchanged `503`
status. Failure or uncertainty of that error-result transport is not retried.
A later strict duplicate read may prove `completed`, `failed`, or
`in_progress`; it returns only `duplicate_completed`, `duplicate_failed`, or
`duplicate_in_progress` metadata respectively and performs no work.

All unchanged v1 states retain ADR-123's exact HTTP status. The only new state
that can reach the HTTP surface as a command-result body is
`disclosure_withheld`; it uses status `503`, the exact content-free v2 body,
and `Cache-Control: no-store`. The reused `outcome_unknown` state likewise uses
status `503` with its exact content-free v2 body. `disclosure_failed` has no
HTTP status/body mapping because the sink that could carry it has already
failed. A terminal `failed` row remains failed after any post-readback handoff
failure and is not retried.

A different key cannot reuse the consumed challenge. Same-key duplicates,
different-key losers, inspection, expiry, disconnect recovery, restart, and
process replacement never recreate X0, invoke an operator or gate, claim a
release, emit a disclosure, or return raw v1 output. A process-local registry
is only a secondary live-owner fence and never durable release authority.
Its custody is operation-partitioned and reclaimable. It may bound concurrent
live owners, but no fixed process-lifetime construction-claim count may
deterministically disable later operations. Capacity refusal fails closed
before new custody or claim, and reclamation cannot change the durable row or
make completed/failed work replayable.

The durable idempotency row and request digest contain only ADR-123's existing
content-free scope plus the v2 plan commitment, display digest, and sink adapter
identity. They contain no candidate, disclosure, response-derived commitment
or hash, configuration, provider exception, or transport bytes.

## 10. Exact Limits

ADR-123's limits remain exact. The selected path adds or narrows only:

```text
selected operator stages                              0..32
provider-id UTF-8 bytes                                  255
canonical selection bytes                              16384
canonical construction display bytes                  262144
subject blocks                                        0..4096
canonical subject bytes                              1048576
operator calls per selected stage                           1
operator retries, fallbacks, substitutions                  0
simultaneous construction handlers per operation            1
canonical command-result-v2 bytes                     4194304
HTTP release claims per fresh idempotency row                1
HTTP byte handoff attempts after a proven claim               1
HTTP content-free result handoff attempts per outcome          1
```

The existing prepare-request, packet, displayed-plan envelope,
prepare-result, approval-decision, HTTP body, and HTTP response ceilings remain
unchanged and apply after the new nested objects are added. Preparation
validates every maximum-sized future packet, plan envelope, result, and
approval DTO before persisting a challenge. Oversize creates no challenge,
invokes no provider, and reveals no candidate.

## 11. Fixed Canonical Vectors

All vector JSON below is canonical UTF-8 with no trailing LF. SHA-256 vectors
use lowercase hexadecimal. The HMAC key is the 32 bytes `00` through `1f`, with
the same canonical token as ADR-123:

```text
AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8
```

The unchanged ADR-123 control vector remains exactly
`hmac-sha256:785152fd64bebc85c713c969a339f95c64dda4d946df8c5a68b714b7c6edb367`.

### 11.1 Host roles, authority scope, selection, profile, and configuration

The exact canonical host-role revision envelope is:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.sequential.response_construction.host_role_revision.v1","host_roles":{"authority":{"binding_scope_commitment_source":"outer_sequential_authority_scope_digest","contract_id":"agent.run.sequential.response_construction.authority.v1","scope_digest_protocol":"agent.run.sequential.authority_scope_digest.v1","scope_schema_id":"agent.run.sequential.authority_scope.v1"},"failure_policy":"withhold","fallback_policy":"none","gate":{"adapter_id":"agent.run.sequential.public_response_gate.v1","contract_id":"agent.run.sequential.public_response_gate.v1","subject_contract_id":"agent.run.sequential.public_text_subject.v1"},"initiator":{"initiator_id":"local.node.operator","kind":"host"},"port":{"contract_id":"agent.run.sequential.response.before_disclosure.v1","sink_contract_id":"agent.run.sequential.public_response_disclosure.v1","subject_contract_id":"agent.run.sequential.public_text_subject.v1","transform_protocol":{"contract_digest":"sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b","contract_id":"agent.run.sequential.response.transform.public_text.v1","steward_plugin_id":"ai.branespace.core.agent_runtime"}},"profile":{"profile_id":"agent.run.sequential.response_construction.explicit.v1","profile_revision":"sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596"},"retry_policy":"none","sink":{"adapter_by_origin":{"local.cli":"agent.run.sequential.public_response_sink.local_cli.v1","local.http":"agent.run.sequential.public_response_sink.local_http.v1"},"command_result_schema_id":"agent.run.sequential.command_result.v2","contract_id":"agent.run.sequential.public_response_disclosure.v1","destination_scope_commitment_source":"outer_sequential_authority_scope_digest","subject_contract_id":"agent.run.sequential.public_text_subject.v1"},"source":{"adapter_id":"agent.run.sequential.response_source.v1","contract_id":"agent.run.sequential.response_source.v1","response_schema_id":"agent.run.sequential.response.v1","source_result_commitment_protocol":"agent.run.sequential.response_source_result_commitment.v1","subject_contract_id":"agent.run.sequential.public_text_subject.v1","supported_port_contract_ids":["agent.run.sequential.response.before_disclosure.v1"]},"steward_plugin_id":"ai.branespace.core.agent_runtime","subject":{"contract_id":"agent.run.sequential.public_text_subject.v1"}}}
```

Its exact suite digest is:

```text
sha256:dcf51ff387c4a187d4f1b986b34eda77e8e68f89203a741f06eecffedb916f29
```

The envelope is exactly 2,431 canonical UTF-8 bytes with no trailing LF.

Using the CLI v2 plan vector's binding digest and plan commitment, the exact
outer authority-scope digest envelope is:

```json
{"authority_scope":{"authority_mode":"direct_command","binding_digest":"sha256:3333333333333333333333333333333333333333333333333333333333333333","computer_output_flow_id":"computer.output_to_agent_bound_model_and_local_operator.v1","execution_profile":"agent.run.sequential.trusted_host.v1","initiator":{"actor_id":"local.node.operator","authority_mode":"direct_command","caller_plugin_id":null,"command_origin":"local.cli","kind":"local_operator","schema_id":"agent.run.initiator.v1","schema_version":1},"plan_commitment":"hmac-sha256:563c9bda91c552b091b61b60b87e15d58c39d209422149b7e820e5ac691a7570","schema_id":"agent.run.sequential.authority_scope.v1","schema_version":1},"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.sequential.authority_scope_digest.v1"}
```

Its exact digest, used for every authority scope commitment and the private
destination scope commitment in this vector, is:

```text
sha256:a2691c806272409f13f770edcdd2f32e6b50ebc8302c946463dadce031721c48
```

The exact selection envelope is:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.sequential.response_construction_selection_digest.v1","selection":{"operator_provider_ids":["com.example.response.redact","com.example.response.strip_links"],"schema_id":"agent.run.sequential.response_construction_selection.v1","schema_version":1}}
```

Its digest is:

```text
sha256:98800e840faff42479414a52c9e1cc5960c64a7feafc9e5fa1bbb08da6817598
```

The explicit zero-stage selection envelope and digest are:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.sequential.response_construction_selection_digest.v1","selection":{"operator_provider_ids":[],"schema_id":"agent.run.sequential.response_construction_selection.v1","schema_version":1}}
```

```text
sha256:93750387bc9051f149f92317e2620b1ad7320c68e2fe43ba07ae7ce85ec085d3
```

Reversing only the two provider ids produces this exact envelope and digest:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.sequential.response_construction_selection_digest.v1","selection":{"operator_provider_ids":["com.example.response.strip_links","com.example.response.redact"],"schema_id":"agent.run.sequential.response_construction_selection.v1","schema_version":1}}
```

```text
sha256:1baf11ed6ef6f795354180f8cb81d43e89c4ab514a84d0d7d25ed6c7e0a0439f
```

The exact canonical profile-revision envelope is:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.sequential.response_construction_profile_revision.v1","profile":{"configuration":{},"construction_port_id":"agent.run.sequential.response.before_disclosure.v1","failure_policy":"withhold","fallback_policy":"none","gate_id":"agent.run.sequential.public_response_gate.v1","operator_contract_id":"agent.run.sequential.response.transform.public_text.v1","profile_id":"agent.run.sequential.response_construction.explicit.v1","retry_policy":"none","sink_contract_id":"agent.run.sequential.public_response_disclosure.v1","stage_cardinality":{"maximum":32,"minimum":0},"stage_order":"selection_order","stage_requirement":"required","subject_id":"agent.run.sequential.public_text_subject.v1"}}
```

It produces the profile revision in Section 3.1. The configuration envelope in
Section 3.4 produces its listed digest.

### 11.2 Subject boundaries and construction display

The zero-block and one-Unicode-block subject bytes are exactly:

```json
{"blocks":[],"schema_version":1}
```

```json
{"blocks":[{"text":"π","type":"text"}],"schema_version":1}
```

The first is 32 UTF-8 bytes. The second is 59. A one-block subject whose text
is the ASCII scalar `x` repeated 1,048,519 times is exactly 1,048,576 canonical
bytes and accepts; one additional `x` rejects.

Using the package, profile, selection, and configuration digests above, the
exact CLI display envelope is:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.sequential.response_construction_display_digest.v1","display":{"command_result_schema_id":"agent.run.sequential.command_result.v2","construction_port_id":"agent.run.sequential.response.before_disclosure.v1","containment":"none","execution_location":"local_same_process","failure_policy":"withhold","fallback_policy":"none","gate_id":"agent.run.sequential.public_response_gate.v1","mediated_nested_effects":"none","operator_capability_name":"agent.run.sequential.response.transform","operator_contract_digest":"sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b","operator_contract_id":"agent.run.sequential.response.transform.public_text.v1","operator_request_schema_id":"agent.run.sequential.response.transform.request.public_text.v1","operator_response_schema_id":"agent.run.sequential.response.transform.response.public_text.v1","profile_id":"agent.run.sequential.response_construction.explicit.v1","profile_revision":"sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596","purpose":"Transform the current public response candidate before mandatory host disclosure gating.","retry_policy":"none","schema_id":"agent.run.sequential.response_construction_display.v1","schema_version":1,"selection":{"operator_provider_ids":["com.example.response.redact","com.example.response.strip_links"],"schema_id":"agent.run.sequential.response_construction_selection.v1","schema_version":1},"selection_digest":"sha256:98800e840faff42479414a52c9e1cc5960c64a7feafc9e5fa1bbb08da6817598","sink_adapter_id":"agent.run.sequential.public_response_sink.local_cli.v1","sink_contract_id":"agent.run.sequential.public_response_disclosure.v1","source_adapter_id":"agent.run.sequential.response_source.v1","source_response_schema_id":"agent.run.sequential.response.v1","stages":[{"activated_manifest_digest":"sha256:7777777777777777777777777777777777777777777777777777777777777777","capability_name":"agent.run.sequential.response.transform","configuration_digest":"sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7","contract_digest":"sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b","contract_id":"agent.run.sequential.response.transform.public_text.v1","handler_shape":"immutable_subject_transform.v1","ordinal":1,"provider_id":"com.example.response.redact","provider_plugin_id":"com.example.redaction","risk_class":"high","runtime_artifact_revision":"sha256:9999999999999999999999999999999999999999999999999999999999999999","steward_plugin_id":"ai.branespace.core.agent_runtime"},{"activated_manifest_digest":"sha256:8888888888888888888888888888888888888888888888888888888888888888","capability_name":"agent.run.sequential.response.transform","configuration_digest":"sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7","contract_digest":"sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b","contract_id":"agent.run.sequential.response.transform.public_text.v1","handler_shape":"immutable_subject_transform.v1","ordinal":2,"provider_id":"com.example.response.strip_links","provider_plugin_id":"com.example.link_policy","risk_class":"high","runtime_artifact_revision":"sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","steward_plugin_id":"ai.branespace.core.agent_runtime"}],"subject_id":"agent.run.sequential.public_text_subject.v1"}}
```

Its exact digest is:

```text
sha256:ee33c40a03237572ad13b1be5402a7e4bb570a06c8d6ce4bd550945c591bb84b
```

Changing only the sink adapter to the HTTP adapter produces:

```text
sha256:0352dca8868fd13da688fd8df34df181d253641ac8ac8b1c0014a83da76da78f
```

### 11.3 Fixed V2 plan HMAC vector

`V2_PLAN_HMAC_VECTOR_CANONICAL_JSON`

The exact canonical v2 plan-envelope bytes are:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.plan_commitment.hmac_sha256.v2","plan":{"actor_id":"local.node.operator","agent_binding_digest":"sha256:3333333333333333333333333333333333333333333333333333333333333333","agent_provider_id":"agent.example","agent_provider_plugin_id":"plugin.agent.example","agent_runtime_artifact_revision":"sha256:1111111111111111111111111111111111111111111111111111111111111111","agent_worker_containment":"none","agent_worker_trust_class":"trusted_local_plugin","approval_method":"agent.run.approval.controlling_tty_exact_phrase.v1","authority_scope":"app_home:/tmp/brane","challenge_expires_at":"2026-07-26T12:05:00Z","challenge_id":"00000000-0000-4000-8000-000000000001","command_name":"kernel.agent_runs.invoke","command_origin":"local.cli","computer_allowance":2,"computer_binding_digest":"sha256:4444444444444444444444444444444444444444444444444444444444444444","computer_cwd":"/tmp","computer_output_flow_id":"computer.output_to_agent_bound_model_and_local_operator.v1","computer_predicates":[{"approval_requirement":"run_delegated","executable":"/bin/printf","predicate_kind":"exact_executable","predicate_ordinal":1,"schema_id":"computer.execute.predicate.run_delegated.v1","schema_version":1}],"concurrency":1,"delegation_lifetime_seconds":600,"execution_profile":"agent.run.sequential.trusted_host.v1","host_generation_id":"00000000-0000-4000-8000-000000000004","invocation_id":"00000000-0000-4000-8000-000000000002","issued_at":"2026-07-26T12:00:00Z","limits_digest":"sha256:6666666666666666666666666666666666666666666666666666666666666666","memory_mode":"bound","memory_observe_provider_id":"memory.observe.example","memory_plugin_id":"plugin.memory.example","memory_recall_provider_id":"memory.recall.example","memory_scope_id":"memory.scope.example","model_data_egress_class":"external_provider","model_id":"example-model","model_provider_class":"cloud_api","model_provider_id":"model.example","model_provider_plugin_id":"plugin.model.example","policy_digest":"sha256:5555555555555555555555555555555555555555555555555555555555555555","presenter_id":"agent.run.presenter.local_cli_controlling_tty.v1","presenter_nonce":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA","presenter_session_id":null,"principal_class":"current_user","request":{"goal":[{"text":"vector","type":"text"}],"schema_version":1},"request_schema_id":"agent.run.request.v1","resource_descriptor_digest":"sha256:2222222222222222222222222222222222222222222222222222222222222222","resource_reference":"00000000-0000-4000-8000-000000000005","response_construction":{"command_result_schema_id":"agent.run.sequential.command_result.v2","construction_port_id":"agent.run.sequential.response.before_disclosure.v1","containment":"none","execution_location":"local_same_process","failure_policy":"withhold","fallback_policy":"none","gate_id":"agent.run.sequential.public_response_gate.v1","mediated_nested_effects":"none","operator_capability_name":"agent.run.sequential.response.transform","operator_contract_digest":"sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b","operator_contract_id":"agent.run.sequential.response.transform.public_text.v1","operator_request_schema_id":"agent.run.sequential.response.transform.request.public_text.v1","operator_response_schema_id":"agent.run.sequential.response.transform.response.public_text.v1","profile_id":"agent.run.sequential.response_construction.explicit.v1","profile_revision":"sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596","purpose":"Transform the current public response candidate before mandatory host disclosure gating.","retry_policy":"none","schema_id":"agent.run.sequential.response_construction_display.v1","schema_version":1,"selection":{"operator_provider_ids":["com.example.response.redact","com.example.response.strip_links"],"schema_id":"agent.run.sequential.response_construction_selection.v1","schema_version":1},"selection_digest":"sha256:98800e840faff42479414a52c9e1cc5960c64a7feafc9e5fa1bbb08da6817598","sink_adapter_id":"agent.run.sequential.public_response_sink.local_cli.v1","sink_contract_id":"agent.run.sequential.public_response_disclosure.v1","source_adapter_id":"agent.run.sequential.response_source.v1","source_response_schema_id":"agent.run.sequential.response.v1","stages":[{"activated_manifest_digest":"sha256:7777777777777777777777777777777777777777777777777777777777777777","capability_name":"agent.run.sequential.response.transform","configuration_digest":"sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7","contract_digest":"sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b","contract_id":"agent.run.sequential.response.transform.public_text.v1","handler_shape":"immutable_subject_transform.v1","ordinal":1,"provider_id":"com.example.response.redact","provider_plugin_id":"com.example.redaction","risk_class":"high","runtime_artifact_revision":"sha256:9999999999999999999999999999999999999999999999999999999999999999","steward_plugin_id":"ai.branespace.core.agent_runtime"},{"activated_manifest_digest":"sha256:8888888888888888888888888888888888888888888888888888888888888888","capability_name":"agent.run.sequential.response.transform","configuration_digest":"sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7","contract_digest":"sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b","contract_id":"agent.run.sequential.response.transform.public_text.v1","handler_shape":"immutable_subject_transform.v1","ordinal":2,"provider_id":"com.example.response.strip_links","provider_plugin_id":"com.example.link_policy","risk_class":"high","runtime_artifact_revision":"sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","steward_plugin_id":"ai.branespace.core.agent_runtime"}],"subject_id":"agent.run.sequential.public_text_subject.v1"},"response_construction_display_digest":"sha256:ee33c40a03237572ad13b1be5402a7e4bb570a06c8d6ce4bd550945c591bb84b","schema_id":"agent.run.plan.sequential_trusted_host.v2","schema_version":2,"warning_id":"agent.run.warning.trusted_host_delegation.v2"}}
```

The exact result is:

```text
plan commitment  hmac-sha256:563c9bda91c552b091b61b60b87e15d58c39d209422149b7e820e5ac691a7570
fingerprint      563c9bda91c552b0
approval phrase  run 563c9bda91c552b0
```

### 11.4 HTTP start digest

For the HTTP form of the display in Section 11.2, the exact start envelope is:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.http_start_request_digest.sequential.v2","start_request":{"authority_scope":"app_home:/tmp/brane","binding_digest":"sha256:3333333333333333333333333333333333333333333333333333333333333333","challenge_id":"00000000-0000-4000-8000-000000000001","command_origin":"local.http","execution_profile":"agent.run.sequential.trusted_host.v1","invocation_id":"00000000-0000-4000-8000-000000000002","plan_commitment":"hmac-sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","response_construction_display_digest":"sha256:0352dca8868fd13da688fd8df34df181d253641ac8ac8b1c0014a83da76da78f","sink_adapter_id":"agent.run.sequential.public_response_sink.local_http.v1"}}
```

Its digest is:

```text
sha256:048316e0b47ad413d75be40120d65b05b58101a6875f93a017842514dd1ce790
```

The repeated fixture digests are vector inputs, not mounted-provider or
authority claims.

### 11.5 Private source-result commitment

The exact canonical source-result envelope is:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.sequential.response_source_result_commitment.v1","response":{"final_move_id":"00000000-0000-4000-8000-000000000022","job_id":"00000000-0000-4000-8000-000000000020","move_count":1,"output":[{"text":"vector response","type":"text"}],"run_id":"00000000-0000-4000-8000-000000000021","schema_id":"agent.run.sequential.response.v1","schema_version":1}}
```

It is exactly 433 canonical UTF-8 bytes with no trailing LF. Its private,
transient commitment is:

```text
sha256:a45fae2418d4e28bdaee9bf543f6b02cad5c4dcbc7c26958521746eb7878d58c
```

## 12. Required Conformance

Production eligibility requires focused tests proving at least:

- absence of a selection executes ADR-123 v1 and reproduces every existing v1
  canonical byte and digest vector unchanged;
- every v1/v2 mixed nesting, downgrade, unknown field, wrong schema identity,
  cross-warning proof, cross-family start digest, and cancellation-only v2
  result state rejects before mutation;
- zero stages still use v2, display zero explicitly, apply the final gate, and
  never become a v1 pass-through;
- selection order is retained; swapping two provider ids, stage ordinals,
  runtime identities, configuration digests, or sink adapters changes the
  display digest and plan HMAC and invalidates prior approval; repeated provider
  ids remain distinct ordinals and are each invoked once;
- 32 stages succeed in exact order; stage 33, block 4097, the exact subject-
  byte boundary vector and its one-byte-over limit, empty block text, lone
  surrogates, and malformed provider output fail closed without truncation;
- only selected providers receive their current generation, exactly once each;
  no provider receives producer lifecycle or an ADR-122 computer callback;
- generic capability invocation, preflight, and trace paths reject the exact
  transform capability before catalog lookup, routing, or provider work;
- source, stage, gate, authority, stop, and custody failures with a proven
  unopened sink yield withholding, invoke no later participant, and expose no
  candidate or provider text;
- a known post-claim sink failure and an uncertain preterminal sink outcome are
  distinct; neither retries or releases raw/last-good content;
- stop/admission races prove the atomic `accepting -> stopping` ordering, and a
  non-returning handler never becomes release-eligible;
- CLI success writes one canonical v2 result once; partial/failed writes do not
  retry; withholding and uncertainty emit only their fixed diagnostics and
  content-free results;
- concurrent threads and processes produce one HTTP `in_progress -> completed`
  release-claim winner under the same serialization as sink-authority
  revocation; a revocation winner emits nothing;
- more than 4,096 sequential operations, interleaved with withholding and
  pre-source refusal attempts, still permit a later unrelated successful
  operation; secondary-registry exhaustion fails before custody/claim, and
  reclamation or restart never erases a durable replay barrier or imposes a
  lifetime operation-count ceiling;
- crash before claim permits no implicit work; CAS/readback uncertainty makes
  only one content-free v2 `outcome_unknown` response attempt and is
  conservatively in-progress; crash after completed readback never
  redispatches; and post-completed transport failure never reopens the row;
- same-key and different-key duplicates, restart, disconnect, inspection, and
  expiry are metadata-only and never reconstruct X0, invoke a participant, or
  disclose content;
- database rows and Branespace-owned events, traces, inspection, logs, errors,
  and diagnostics contain no X0/Xi, disclosure, response-derived digest,
  configuration, token, provider exception, path, callable, or traceback local;
  the same-user exclusions in Section 7.2 are verified as trust-model canaries;
  and
- adversarial provider objects and `BaseException` paths cannot trigger owned
  representation, `__class__`, descriptor, equality, hashing, iteration, or
  exception-formatting callbacks outside the protected failure boundary;
  awaitable, task, generator, and cancellation-suppressing results reject, and
  every Branespace-owned cleanup/completion callback remains total and content-
  free.

These are conformance requirements, not release evidence. ADR-125's separate
eligibility, integrated rehearsal, clean-coordinate, and release-qualification
gates still apply.
