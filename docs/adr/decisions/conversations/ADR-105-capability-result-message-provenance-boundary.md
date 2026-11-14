# ADR-105: Durable Invocation Provenance, Causality, And Input Lineage Boundary

Date: 2026-07-07

## Status

Accepted

Clarified 2026-11-14 with ADR-095/138/175: verified generation ancestry retains
complete source provenance under the owner-approved delta representation.

Owner-approved in-place amendment, 2026-10-25: shared model-aware compaction;
see the dated amendment below and coordinated ADR-071/095 ownership.

Amended by ADR-134 on 2026-08-22 to admit exact Agent Run Job/Run/Move output
provenance for one generated conversation message without mislabeling the
message as direct model output or semantic assistant authorship.

## Context

ADR-079 keeps model invocation events metadata-only. ADR-034 does the same for
generic capability invocation traces. ADR-088 stores message content behind
object references, and ADR-103 keeps semantic authorship separate from
operational and production evidence.

Those boundaries need durable links that answer four different questions:

```text
Which messages entered a model request?
Which model invocation produced a message?
Which capability invocation is represented by a result message?
Which completed model invocation explicitly requested a capability attempt?
```

Chronology, adjacency, matching text, provider roles, and shell grouping do
not answer those questions.

## Decision

branespace records invocation provenance and causality as typed relations
between existing messages and terminal events. Event payloads remain bounded
metadata; user content, model output, capability payloads, and secrets remain
outside those events.

The accepted relations are:

| Relation | Participants | Meaning |
| --- | --- | --- |
| `core.message.used_as_model_invocation_input` | `message` brane, `model_invocation_event` terminal event | The message supplied content to that exact model invocation. |
| `core.message.generated_by_model_invocation` | `message` brane, completed `model_invocation_event` | The message represents validated output produced by that completed model invocation. |
| `core.message.generated_by_capability_invocation` | `message` brane, `capability_invocation_event` trace | The message is an explicit durable representation of that capability invocation's result. |
| `core.model_invocation.requested_capability_invocation` | completed `model_invocation_event`, `capability_invocation_event` trace | Trusted local authority explicitly asserts that the completed model invocation requested that capability attempt. |

The exact participant shapes are:

```text
core.message.used_as_model_invocation_input
  role=message,                target_type=brane, target_id=<message-id>
  role=model_invocation_event, target_type=event, target_id=<terminal-model-event-id>

core.message.generated_by_model_invocation
  role=message,                target_type=brane, target_id=<message-id>
  role=model_invocation_event, target_type=event, target_id=<completed-model-event-id>

core.message.generated_by_capability_invocation
  role=message,                     target_type=brane, target_id=<message-id>
  role=capability_invocation_event, target_type=event, target_id=<capability-trace-event-id>

core.model_invocation.requested_capability_invocation
  role=model_invocation_event,      target_type=event, target_id=<completed-model-event-id>
  role=capability_invocation_event, target_type=event, target_id=<capability-trace-event-id>
```

The first three relation names extend shared message vocabulary and are
declared by the inert `ai.branespace.core.conversations` source manifest.
Runtime creation still requires an admitted operation; source declaration is
not authority.

## Exact Model-Input Lineage

Every durable message whose selected content enters a model request must be
linked through `core.message.used_as_model_invocation_input` to that
invocation's terminal event. Messages not used by the request must not be
linked.

For the current context-bound conversation bridge, exact input lineage means:

- every selected prior context message is linked;
- the newly submitted message is linked;
- selection occurs before the submitted message is appended, so it cannot
  appear twice;
- no unrecorded prior conversation message, hidden system prompt, memory,
  artifact, or tool result enters the request;
- required input relations are recorded as one all-or-none graph batch before
  any output message is appended.

The relation records exact lineage at the current message-level contract. If a
future operation transforms part of a message, combines non-message data, or
uses multimodal object fragments, it needs provenance precise enough for those
inputs rather than overstating this relation.

Input lineage applies even when provider execution fails after receiving the
request, provided a valid terminal event exists. The submitted message remains
durable because it represents real local intent. If the terminal event is
missing, no relation may invent it. Failure to record the complete required
input batch prevents model-output message creation.

## Model Output Provenance

A message may use `core.message.generated_by_model_invocation` only when:

- the provider invocation succeeded;
- the terminal event is `kernel.model.invocation.completed`;
- the response passed the accepted model response contract;
- generic capability tracing succeeded;
- required input lineage was recorded; and
- the output content is valid for the message schema in use.

The output message and its provenance relation are recorded together as
required graph facts. A failed, invalid, untraced, or partially evidenced
invocation does not produce a fake, empty, partial, or error-looking output
message.

Input and output relations are production evidence only. They do not identify
an assistant, define a turn, select future context, prove truth, grant
authority, or store prompt/output bytes.

## Capability Result Representations

`kernel.capability.invocation.traced` remains a metadata-only event. A result
message is an explicit representation supplied by a trusted caller, not a
reconstruction or dump of a raw provider response.

The accepted recording operation validates an existing conversation and an
existing valid capability trace, then records the required message, content,
membership, content-reference, and
`core.message.generated_by_capability_invocation` graph facts together. The
first representation uses caller-supplied bounded `core.message.content.v1`
text blocks. A trace may represent a successful or failed attempt; the
relation says which invocation the representation concerns, not that the
invocation succeeded or the representation is complete, accurate, trusted,
or safe.

Not every capability invocation produces a message. The relation does not
make a result eligible for model context. Context admission remains an
explicit, policy-gated, operation-bound decision under ADR-095. If a result
message is later used, the later invocation also records
`core.message.used_as_model_invocation_input`.

## Explicit Model-To-Capability Causality

`core.model_invocation.requested_capability_invocation` is created only from
two existing validated events:

- a `kernel.model.invocation.completed` event with a valid completed terminal
  payload; and
- a `kernel.capability.invocation.traced` event with a valid trace payload in
  any accepted trace state.

A trusted-local recording operation supplies both event ids. Recording is
idempotent for the exact pair and accepted participant shape: it returns the
existing relation when found and otherwise creates one relation.

The relation asserts request causality for the capability attempt. It does
not prove that a provider emitted a native tool-call block, validate arguments,
grant capability authority, invoke the capability, assert success, persist a
payload, make a result context-eligible, or define an agent move. Capability
execution still passes its independent capability, provider, permission,
binding, and policy gates.

Causality must never be inferred from event time, message proximity, matching
text, tool-looking JSON, provider identity, or later context use.

## Inspection

Trusted-local read-only inspection may traverse these relations from either
message or event anchors and return bounded event and relation metadata. It
may also compose the already-recorded facts into this diagnostic chain:

```text
input message(s)
-> terminal model invocation
-> explicitly requested capability trace
-> optional capability-result message
-> optional follow-up model invocation that used that message
```

Inspection does not initialize storage, append events, create or repair
relations, invoke providers, reveal message content, or infer missing edges.
Malformed participants and incomplete chains are bounded diagnostic states.
Chain completeness is not authoritative workflow state, a conversation turn,
or proof of semantic dependence.

No turn-step coordinator is accepted here. Existing inspection composes
durable facts only; it does not parse model output, choose a capability,
execute a tool, record a result, call a follow-up model, retry, stream, or
group jobs/runs/moves.

## Metadata Discipline

Model terminal events, capability trace events, provenance queries, causality
queries, and chain inspection may expose bounded identities, event types,
states, provider/model/capability selection, schema ids, authority digests,
safe reason codes, and structural diagnostics.

They must not expose or persist:

- prompt or model-output text;
- raw model or capability request/response payloads;
- provider tool-call payloads or arguments;
- message content or object bytes;
- headers, settings, secret references, secret values, or connection values;
- private context packets or hidden runtime state.

## Stewardship Boundary

`core.model_invocation.requested_capability_invocation` is generic invocation
provenance: neither participant is a conversation or message. Its proper
long-term steward is `core.models` or a separately accepted generic invocation
provenance contract.

The current declaration in `ai.branespace.core.conversations` and the current
conversation-namespaced recording/inspection services are legacy ownership
debt retained for compatibility. New work must not deepen that coupling. A
future coordinated migration must move declaration, service ownership,
callers, inspection, and compatibility tests together; this ADR does not
pretend that migration has occurred or invent a new steward id.

## Consequences

branespace can inspect exact message-level model inputs, validated model
outputs, capability-result representations, and explicit model-to-capability
request causality without persisting private payloads or inferring causality
from chronology. The remaining stop lines are deliberate: provenance is not
authorship, authority, trust, context eligibility, a provider tool protocol, a
turn, or an agentic loop.

### Derived compaction input (2026-10-25)

ADR-095's owner-approved compaction amendment records the exact immutable summary
actually supplied to a model separately from its transitive source coverage.
Source-message provenance must not falsely claim the original text was sent.
Current source/deletion checks also govern summary reuse and authorized expansion.

ADR-095/138's 2026-11-14 amendment records generation and selection changes with
verified full checkpoints. Expanding that ancestry must recover every unit's
source and the exact generation supplied to the model. Missing or tampered
ancestry is not evidence of use. Legacy direct input relations retain their
existing validation and are not replaced by inferred chronological provenance.
