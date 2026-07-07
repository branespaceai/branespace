# ADR-110: Model Capability Request Causality Inspection Boundary

Date: 2026-07-07

## Status

Accepted

Implementation status: implemented as read-only app-service inspection and
trusted local CLI JSON output with focused tests and architecture guards. No
causality recording, turn-step coordinator, model-output parsing, provider
tool-call API, automatic capability invocation, context assembly behavior,
context eligibility, result-message inclusion, jobs/runs/moves orchestration,
streaming, retries, migrations, tables, projections, HTTP routes, or Web Shell
behavior are accepted by this ADR.

## Context

ADR-108 accepted the source relation:

```text
core.model_invocation.requested_capability_invocation
```

ADR-109 accepted a trusted local operation that records that relation for one
completed model invocation event and one capability invocation trace event.

Once the relation exists, branespace needs a small diagnostic path to inspect
the causality edge from either anchor:

```text
model invocation event -> requested capability invocation traces
capability trace event -> requesting model invocation events
```

This must remain metadata-only. Inspection must not become another way to run
providers, invoke capabilities, include tool results in context, or infer
causality from chronology.

## Decision

branespace accepts read-only model capability request causality inspection in
the conversation app-service layer.

The accepted app-service operations are:

```text
inspect_model_invocation_capability_request_links
inspect_capability_invocation_model_request_links
```

The accepted trusted local CLI surface is:

```text
branespace conversations causality model-request <model_invocation_event_id>
branespace conversations causality capability-request <capability_invocation_trace_event_id>
```

The implementation reads:

- the anchor event metadata;
- relations of type
  `core.model_invocation.requested_capability_invocation` that target the
  supplied event id;
- the opposite event metadata for each relation.

The result includes relation metadata and bounded event summaries only.

## Boundary Rules

### 1. Read-Only

Inspection does not append events, create relations, create branes, update
records, run models, invoke capabilities, append messages, or write objects.

Missing databases are reported as inspection metadata and must not cause home
or database creation.

### 2. Bidirectional Anchors

The model-anchored query starts from a supplied terminal model invocation event
id and returns causality relations that point to capability invocation trace
events.

The capability-anchored query starts from a supplied capability invocation
trace event id and returns causality relations that point to model invocation
events.

Both directions inspect the same source relation. They do not introduce a new
relation type or relation-specific table.

### 3. Metadata-Only Output

Inspection may return:

- relation id, type, source event id, and created timestamp;
- model invocation event id, type, sequence, terminal state, caller plugin id,
  provider ids, model id, schema ids, authority scope metadata, and terminal
  reason;
- capability trace event id, type, sequence, invocation id, command metadata,
  caller plugin id, capability name, provider ids, selected risk class,
  invocation state, error summaries, and persistence flags;
- relation structural errors such as missing expected participants.

Inspection must not return raw model output, provider request payloads,
provider tool-call payloads, tool arguments, raw capability responses,
capability result message content, context packets, prompts, secrets, or
connection values.

### 4. No Causality Inference

The inspection operations only read existing
`core.model_invocation.requested_capability_invocation` relations.

They do not infer request causality from:

- event chronology;
- shared conversation ids;
- message proximity;
- provider output text;
- tool-call-looking JSON;
- capability trace timing.

### 5. No Context Eligibility

Inspecting a relation does not make a capability result eligible for model
context.

Future context assembly may use causality as diagnostic metadata, but prompt
eligibility still requires accepted context-bound model operations or future
context assembly bindings.

### 6. No HTTP Or Web Shell

This ADR accepts app-service and trusted local CLI inspection only.

It does not add HTTP routes, Web Shell controls, remote API access, background
workers, or autonomous triggers.

### 7. No Storage Expansion

The existing event ledger and relation ledger are sufficient.

This ADR does not add migrations, tables, indexes, projections, materialized
views, object writes, artifact writes, or relation-specific persistence.

## Consequences

Positive consequences:

- ADR-109 causality relations are inspectable from either side;
- diagnostic output remains bounded and metadata-only;
- malformed relation participants are visible without repairing or mutating
  ledger state;
- the CLI can validate real traces without adding coordinator behavior;
- HTTP, Web Shell, provider runtime, capability invocation runtime, and plugin
  runtime stay untouched.

Negative consequences:

- the CLI now has another trusted local conversation inspection group;
- the relation ledger remains the only lookup mechanism for this slice;
- there is still no correction, confidence, evidence, grouping, or
  supersession model for causality assertions;
- a real turn-step coordinator still needs a future boundary before it can
  automate this flow.

## Non-Goals

This ADR does not accept:

- recording causality relations;
- automatic model-to-tool execution;
- model-output parsing;
- provider tool-call APIs;
- tool-call or tool-result content blocks;
- capability request payload inspection;
- raw model output or raw capability response reveal;
- context assembly runtime;
- context eligibility decisions;
- prompt construction;
- jobs, runs, moves, retries, or streaming;
- HTTP routes;
- Web Shell behavior;
- migrations, tables, projections, or indexes.

## Verification

The implementation is covered by:

- app-service tests for model-anchored inspection, capability-anchored
  inspection, missing database behavior, and malformed relation participants;
- CLI tests for both anchor directions and metadata-only output;
- architecture guards that keep inspection scoped out of HTTP, Web Shell,
  model provider runtime, capability invocation runtime, plugin runtime, and
  SQLite migrations.
