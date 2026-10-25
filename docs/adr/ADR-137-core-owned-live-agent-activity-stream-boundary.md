# ADR-137: Core-Owned Live Agent Activity Stream Boundary

Date: 2026-08-23

## Status

Accepted

Owner-approved in-place amendment, 2026-10-25: shared model-aware compaction;
see the dated amendment below and coordinated ADR-071/095 ownership.

Accepted on 2026-08-23 after the owner required real model token streaming and
Codex-style Agentic progress that survives ordinary Shell refresh without
making the browser execution owner.

Amended 2026-09-15 on the owner's instruction: an unconstructed function-tool
conversation may show one complete, Core-owned answer snapshot after confirmed
successful Agent terminalization, before mandatory Memory follow-up and final
conversation publication. This is a provisional snapshot, never token replay.
ADR-159 retains the exact response-construction disclosure boundary.

Amends: ADR-116, ADR-123, ADR-134

Builds on ADR-040, ADR-042, ADR-105, ADR-125, ADR-126, and ADR-136.

Amended by ADR-171 on 2026-10-25 for private pre-execution context-operation
progress with durable revisions, without a fabricated accepted turn.

## Context

ADR-134 currently exposes only reconnectable durable lifecycle snapshots and
explicitly forbids replaying a completed answer as fake token streaming. Model
providers may deliver real incremental output, and dynamic agent engines may
run multiple internal model calls and tools before their final response, but
the current provider context and session stream have no typed live-activity
boundary.

Putting the provider request or agent loop in browser custody would break the
durable session guarantee. Persisting every token in the event ledger would
turn transport fragments into canonical domain truth and expose private or
secret-bearing content. Returning hidden chain-of-thought would create an
unsupported privacy and model-behavior contract.

The architecture admission gate is met. Durable Web Shell sessions, direct
model providers, and the sequential agent engine are concrete consumers; live
activity ownership, buffering, reconnect, sanitization, and final-truth
semantics cross process and plugin boundaries; fake replay, browser ownership,
durable token events, and a Core-owned transient stream are materially
different alternatives; and session, provider, agent, HTTP, and Shell owners
are known.

## Decision

Core owns one operation-scoped, bounded **live Agent activity stream** for each
claimed durable turn. It is a transient projection of work already owned by
Core. Creating, reading, losing, reconnecting, or closing the stream never
starts, completes, retries, cancels, or transfers a turn.

The closed activity schema is `agent.activity.v1`. Every item has a turn-local
monotonically increasing sequence, timestamp, kind, source class, and a
kind-specific bounded payload. The accepted kinds are:

```text
status
output_text_delta
output_text_snapshot
reasoning_summary
tool_started
tool_progress
tool_completed
tool_failed
```

`output_text_delta` is admitted only when it is an actual incremental fragment
received from the selected provider during the current attempt. A host must not
split or replay an already completed response and label it live.

`output_text_snapshot` is one complete provisional response, reserved for the
Core conversation owner. Its source class is `core` and its exact payload is
`{"text_blocks": [...]}`: a nonempty array of strings with at least one nonempty
string, preserving the final response's complete text blocks. It is admitted only
after confirmed successful Agent terminalization and uses that validated response,
never an inner model result, action envelope, draft, tool payload or reasoning.
An operation-scoped, thread-affine one-use publisher binds the exact session and
turn; ordinary provider and worker activity sinks cannot emit this kind.

For ADR-159 function-tool conversations, no snapshot is admitted whenever response
construction is selected, including an empty operator stack. Otherwise the host
may publish before the mandatory Memory observation attempt; observation, artifact
collection, canonical publication and command-result ordering remain unchanged.
This adds no effect authority, retry, completion proof or stronger confidentiality
guarantee than the existing validated final response.

Immediately before local publication, the conversation owner proves the current
claimed Turn and generation under the same transaction exclusion used by Turn
cancellation. Cancellation that wins first suppresses the snapshot. Cancellation
after delivery cannot retract text already seen; the Shell clears provisional
content on cancellation requested and on terminal failure or uncertainty. A
publisher failure, oversized snapshot or lost transient buffer cannot affect Run
truth or skip mandatory follow-up. A snapshot exceeding the existing 16 KiB item
bound is omitted whole, never truncated or split into artificial deltas.

`reasoning_summary` is a concise engine-authored progress summary suitable for
the user. It is not raw chain-of-thought, hidden model state, scratchpad text,
private prompts, or a claim that the provider exposes internal reasoning.

Tool activity identifies only the bounded public tool display name, lifecycle
state, and a sanitized summary admitted by the tool/agent boundary. Arguments,
results, secrets, local paths, raw computer output, and private content are not
included unless a later exact disclosure contract independently admits them.

### Operation-Scoped Plugin Interface

Core supplies an operation-scoped activity sink to the selected agent and model
provider contexts. The sink is thread-affine or otherwise explicitly scoped,
revoked when the attempt settles, and unavailable outside the exact turn.
Providers and engines cannot choose a session, turn, sequence, durable event id,
or downstream subscriber.

Model providers parse their upstream streaming protocol inside their existing
network-custody boundary, validate bounds, and emit real output deltas through
the sink. They still aggregate and return one complete response that passes the
unchanged terminal response validator. Streaming success without a valid final
response is failure.

An agent engine may keep individual inner model calls non-streaming. It may emit
status, user-safe reasoning summaries, and tool lifecycle items as its own
decomposition progresses. Core owns authority and durable Job/Run/Move facts;
the engine owns semantic planning and the wording of public progress summaries.

### Bounded Buffer And Reconnect

Core retains a process-local ring buffer per active or recently terminal turn.
The first implementation permits at most 512 items, 16 KiB UTF-8 per item, and
1 MiB total retained activity per turn. When necessary it drops the oldest
transient items and reports the new earliest cursor; it never drops or rewrites
durable terminal truth.

The authority-verified session SSE endpoint multiplexes durable `session`
snapshots and transient `activity` items. A client may reconnect with separate
durable-event and activity cursors. Within the same process generation Core
replays retained activity after the cursor. After a process loss, unavailable
transient fragments remain unavailable; the client rereads durable turn state
and the final object-backed message if one exists.

The Shell renders a provisional assistant response from deltas and replaces or
reconciles it with the durable completed message. A refresh never posts another
turn. Multiple projections may observe the same stream without gaining command
authority.

An answer snapshot atomically replaces provisional text blocks, without a typing
animation. The Shell may show a small finishing state until canonical publication;
it does not give the preview durable message identity or use it as model context.
The same activity cursor deduplicates reconnect replay. Durable output always wins;
late snapshots cannot revive cancelled or terminal turns. The HTTP activity stream
sends this additional closed kind only to clients that explicitly opt in, so an
older closed activity decoder retains its existing stream. Process loss does not
recover or replay transient answer custody; ordinary durable readback still governs.

### Final Truth, Failure, And Cancellation

The final validated provider response, generated message, Agent Run facts, and
turn terminal event remain canonical. Activity items are not messages, events,
Memory, model context, audit evidence, permission grants, or completion proof.

If the live stream is interrupted while execution continues, the turn
continues. If provider streaming fails before a valid terminal response, normal
failure or `outcome_unknown` semantics apply. Cancellation may stop forwarding
new activity after the fence but does not claim upstream rollback.

No activity payload may contain credentials, authorization tokens, connection
secrets, raw private chain-of-thought, or unbounded provider data. Logging the
activity body is disabled by default.

## Alternatives Rejected

### Replay The Final Answer One Token At A Time

That lies about latency and provider behavior and cannot expose real agent/tool
progress.

### Let The Browser Call Streaming Providers Directly

The browser would own credentials and execution custody, and closing it would
change backend behavior.

### Persist Every Delta In The Event Ledger

Transport fragments are high-volume, content-bearing projections rather than
stable domain transitions. The final message already owns durable public
content.

### Expose Raw Reasoning Or Tool Payloads

That would leak private content and create a false chain-of-thought contract.

## Consequences

Users receive real token deltas for direct model output and meaningful,
sanitized progress for agentic work while Core remains the execution owner.
Refresh and reconnect are safe, terminal results remain durable, and the UI can
be responsive without confusing transient transport with canonical truth.

### Compaction progress (2026-10-25)

ADR-095's owner-approved compaction operation adds a typed content-free progress
projection for both Basic Inference and Agent rounds. It joins the existing turn
snapshot/activity transport and is backed by retained operation state for readback.
Transient progress is not canonical truth; restart reports retained/interrupted
state without replaying unknown effects. Counts distinguish measured/estimated
values and provider/configured capacity; unknown progress has no fake percentage.
Host-owned compaction status remains visible when response construction suppresses
provider output. Activity never grants disclosure or bypasses the output gate.
