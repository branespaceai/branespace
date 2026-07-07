# ADR-111: Trusted Local Turn-Step Chain Inspection Boundary

Date: 2026-07-07

## Status

Accepted

Implementation status: implemented as read-only app-service inspection and
trusted local CLI JSON output with focused tests and architecture guards. No
turn-step coordinator, model-output parsing, provider tool-call API, automatic
capability invocation, capability argument schema, result-message creation,
follow-up model invocation, context assembly behavior, context eligibility,
jobs/runs/moves orchestration, streaming, retries, migrations, tables,
projections, HTTP routes, or Web Shell behavior are accepted by this ADR.

## Context

ADR-107 defined the future trusted local turn-step coordinator boundary without
implementing it.

ADR-108 through ADR-110 added the durable and inspectable causality edge:

```text
core.model_invocation.requested_capability_invocation
```

ADR-105 and ADR-106 added capability result message provenance:

```text
core.message.generated_by_capability_invocation
```

ADR-092, ADR-093, and ADR-102 added model-turn provenance:

```text
core.message.used_as_model_invocation_input
core.message.generated_by_model_invocation
```

Together, these facts can already describe a small diagnostic chain:

```text
completed model invocation
-> explicitly requested capability invocation trace
-> optional capability result message
-> optional follow-up model invocation that used that result as input
```

The next useful step is not to automate this chain. The next useful step is to
inspect whether the existing facts already form it.

## Decision

branespace accepts a read-only trusted local turn-step chain inspection
operation:

```text
inspect_turn_step_chain
```

The first trusted local CLI surface is:

```text
branespace conversations turn-step inspect
```

The command accepts:

```text
--model-invocation-event-id <event-id>
--capability-invocation-trace-event-id <event-id>
--capability-result-message-id <message-id>                  # optional
--follow-up-model-invocation-event-id <event-id>             # optional
```

The implementation composes existing read-only inspectors:

- model-to-capability request causality inspection;
- capability invocation result-message provenance inspection;
- model invocation message-provenance inspection.

It returns bounded metadata and diagnostics only.

## Boundary Rules

### 1. Read-Only Composition

Inspection does not append events, create relations, create branes, append
messages, write objects, call model providers, invoke capabilities, or update
projections.

Missing databases are reported as inspection metadata and must not cause home
or database creation.

### 2. Existing Facts Only

The operation only reads accepted facts already present in the local ledgers:

- terminal model invocation event metadata;
- capability invocation trace event metadata;
- `core.model_invocation.requested_capability_invocation` relations;
- `core.message.generated_by_capability_invocation` relations;
- `core.message.used_as_model_invocation_input` relations.

It does not infer causality from chronology, prompt text, provider output,
tool-call-looking JSON, conversation proximity, or capability trace timing.

### 3. Optional Result Message

If a capability result message id is supplied, inspection verifies whether that
message is linked to the supplied capability invocation trace by
`core.message.generated_by_capability_invocation`.

If no capability result message id is supplied, inspection lists all message ids
already linked to the supplied trace by that accepted relation.

### 4. Optional Follow-Up Model Invocation

If a follow-up model invocation event id is supplied, inspection lists its
input message ids from `core.message.used_as_model_invocation_input` relations.

It also reports which capability result message ids, if any, were used as
inputs to that follow-up model invocation.

This is diagnostic only. It does not make the result message eligible for
prompt inclusion and does not construct a prompt.

### 5. Metadata-Only Output

Inspection may return:

- event ids and bounded event summaries;
- relation ids, relation types, source event ids, and created timestamps;
- capability result message ids;
- follow-up input relation ids and message ids;
- diagnostics such as missing causality relation, missing result-message link,
  or result message not used as follow-up input.

Inspection must not return raw model output, provider request payloads,
provider tool-call payloads, tool arguments, raw capability responses,
capability result message content, prompts, context packets, secrets, or
connection values.

### 6. No Coordinator Behavior

This ADR does not implement ADR-107's future turn-step coordinator.

The operation does not:

- parse model output;
- choose tools;
- invoke capabilities;
- append capability result messages;
- run follow-up model calls;
- record causality;
- retry or stream steps;
- group a turn-step into a job, run, or move.

### 7. No HTTP Or Web Shell

This ADR accepts app-service and trusted local CLI inspection only.

It does not add HTTP routes, Web Shell controls, remote API access, background
workers, or autonomous triggers.

### 8. No Storage Expansion

The existing event ledger and relation ledger are sufficient.

This ADR does not add migrations, tables, indexes, projections, materialized
views, object writes, artifact writes, or relation-specific persistence.

## Consequences

Positive consequences:

- the existing model/capability/message facts can be inspected as one chain;
- the future coordinator boundary gets real pressure from implemented data;
- incomplete chains become visible without mutating ledger state;
- no provider, tool runtime, context assembly, HTTP, or Web Shell behavior is
  introduced;
- the implementation dogfoods existing inspectors instead of adding another
  resolver abstraction.

Negative consequences:

- the conversation app-service gains another read-only inspection result;
- chain completeness is diagnostic, not authoritative workflow state;
- multiple result messages or duplicate relations are surfaced rather than
  normalized;
- a real coordinator still needs a future ADR before it can automate the flow.

## Non-Goals

This ADR does not accept:

- turn-step coordinator execution;
- automatic capability invocation;
- model-output parsing;
- provider tool-call APIs;
- tool-call or tool-result content blocks;
- tool argument schemas;
- capability request payload inspection;
- raw model output or raw capability response reveal;
- context assembly runtime;
- context eligibility decisions;
- prompt construction;
- result-message creation;
- follow-up model invocation;
- jobs, runs, moves, retries, or streaming;
- HTTP routes;
- Web Shell behavior;
- migrations, tables, projections, or indexes.

## Verification

The implementation is covered by:

- app-service tests for complete chains, missing causality, missing follow-up
  input, and missing database behavior;
- CLI tests for metadata-only chain inspection;
- architecture guards that keep inspection scoped out of HTTP, Web Shell,
  model provider runtime, capability invocation runtime, plugin runtime, and
  SQLite migrations.
