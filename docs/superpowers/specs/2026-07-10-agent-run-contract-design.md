# Distinct Agent Run Contract Design

Date: 2026-07-10

## Status

Historical design evidence; non-authoritative.

This design was recorded with ADR-116 but is not incorporated as a normative
companion. ADR-116 is the architecture authority and prevails if wording
conflicts. Exact pre-consolidation text remains available at annotated tag
`adr-baseline-2026-07-12`.

Amended by ADR-117 on 2026-07-11: the inert `core.agent_runtime` manifest no
longer claims `provides: agent.run`. It continues to declare the accepted event
and relation names; exact `agent.run` package stewardship is deferred until the
provider-handler/public-response membrane is designed.

## Goal

Define one durable, synchronous, model-only agent operation:

```text
explicit agent provider and model binding
-> exact caller and provider authority
-> one host-created Job
-> one host-created Run
-> one host-created Move
-> exactly one host-bound model inference attempt
-> one host-authored Move-to-model-trace relation
-> host-owned terminal lifecycle state
-> transient text response
```

The slice proves the capability and durable-runtime boundary. It does not
implement an agent loop.

## Governing Decision

`agent.run` is a distinct high-risk capability. It is not a mode, profile, or
metadata flag of `model.infer`.

The first execution profile is:

```text
agent.run.single_move.model_only.v1
```

Its cardinality is fixed by Core:

- exactly one Job;
- exactly one Run belonging to that Job;
- exactly one Move, with sequence `1`, belonging to that Run;
- exactly one attempted call through the bound model callback;
- no tools;
- no second Move;
- no retry or continuation.

Provider code owns goal interpretation, prompt construction, and text-output
interpretation. Core owns admission, identities, binding, model authority,
cardinality, lifecycle state, durable metadata, provenance, and the public
response envelope.

## Critical Revision To The Earlier Feasibility Note

The first slice does not expose a provider-facing Job/Run/Move mutation handle.

Core can create and transition the fixed lifecycle around the provider call.
Giving plugin code a runtime mutation handle would add authority that the
provider does not need and would force Core to defend arbitrary transition
attempts, identifiers, and cross-run references.

The provider receives only:

```text
immutable operation binding metadata
+ one revocable invoke_bound_model_inference callback
```

It receives no methods to create, fetch, transition, or select Jobs, Runs, or
Moves. It also receives no generic capability invoker, relation writer, event
appender, transaction object, database handle, or service locator.

This is narrower than the operation-scoped runtime handle proposed in the
external feasibility document and supersedes that part under this contract.

## Contract Names

The first slice defines these exact names:

```text
capability                    agent.run
execution profile             agent.run.single_move.model_only.v1
agent authority schema        agent.run.authority_scope.v1
binding schema                agent.run.binding.v1
runtime requirement schema    agent.run.runtime_requirement.v1
request schema                agent.run.request.v1
provider result schema        agent.run.provider_result.v1
public response schema        agent.run.response.v1
Job metadata schema           agent.run.job_metadata.v1
Move metadata schema          agent.run.move_metadata.v1
model-intent payload schema    agent.run.model_inference_intent.v1
failure payload schema         agent.run.failure_closure.v1
job type                      agent.run.v1
move type                     agent.run.model_inference.v1
agent provider role            agent.run.agent_provider
model role                    agent.run.model_provider
agent runtime event source     kernel.agent.runtime
model-attempt intent event     kernel.agent.move.model_inference.intent_recorded
failure-closure event          kernel.agent.run.failure_closed
provenance relation           core.move.attempted_model_inference
```

Names are versioned where their closed data shape or execution semantics may
change. `agent.run` itself remains the stable capability name.

## Request Contract

`agent.run.request.v1` is a closed JSON object:

```json
{
  "schema_version": 1,
  "goal": [
    {"type": "text", "text": "..."}
  ],
  "metadata": {}
}
```

Rules:

- `schema_version` and `goal` are required; `schema_version` is exactly integer
  `1`.
- `metadata` is optional and, when present, must be empty.
- `goal` is a non-empty array of one or more ordered exact text blocks.
- Each block contains only `type: "text"` and a non-empty string `text`.
- Unknown, missing, nullable, or differently typed object or block fields are
  rejected.
- Raw secret wrappers and non-JSON values are rejected.
- Provider ids, plugin ids, model ids, binding digests, Job/Run/Move ids,
  tools, retries, limits, and routing data are not request fields.

The goal is transient input. It is not copied into runtime payloads or events.

## Provider Result Contract

The agent provider returns `agent.run.provider_result.v1`:

```json
{
  "schema_version": 1,
  "output": [
    {"type": "text", "text": "..."}
  ]
}
```

The object is closed. It contains no durable ids, provider identity, trace id,
state transition, usage object, tool call, or routing field.

`schema_version` and `output` are required; `schema_version` is exactly integer
`1`. `output` is a non-empty array of one or more exact text blocks, each
containing only `type: "text"` and a non-empty string `text`. Unknown, missing,
nullable, or differently typed object or block fields are rejected. Multiple
ordered text blocks are valid.

This is a provider proposal, not the public capability response. Core validates
it only after confirming the bound model attempt and durable terminal facts.

## Public Response Contract

Core synthesizes `agent.run.response.v1` only after successful terminal
commit and readback:

```json
{
  "schema_version": 1,
  "job_id": "...",
  "run_id": "...",
  "move_id": "...",
  "output": [
    {"type": "text", "text": "..."}
  ]
}
```

The ids are host-generated. Provider output cannot add, replace, or suppress
them. Failed operations have no successful response envelope; a dedicated
application result may still expose the host-generated ids for inspection.
`outcome_unknown` also has no successful response envelope and exposes ids only
for later inspection; it is not rewritten as `failed`.

The response object is closed: schema version is exactly integer `1`; all
three ids are non-empty unpadded strings; and `output` is the validated ordered
provider-result block array. Unknown, missing, nullable, or differently typed
fields are rejected.

The first response is text-only because `model.infer.response.v1` is currently
text-only. Images, audio, files, tool calls, and artifact ownership require
later typed contracts.

## Command Admission

The exact dedicated commands are:

```text
kernel.agent_runs.invoke
kernel.agent_runs.authority.grant
kernel.agent_runs.authority.revoke
```

V1 admits only the host-supplied `local.cli` origin. Every other origin,
including `local.http` and `plugin.runtime`, is denied before payload
validation, home or database access, runtime loading, grant reads, binding,
lifecycle creation, provider-context construction, event/relation append, or
provider execution.

The outer invocation trace records `kernel.agent_runs.invoke` and `local.cli`
exactly. Direct app-service calls do not bypass command admission.

The authority commands require explicit caller plugin, agent provider, model
provider, and model ids. They derive all scope fields, execute no provider, and
create no runtime lifecycle. No generic caller-authored authority-scope command
is accepted.

## Dedicated Invocation Path

The generic untyped capability invocation path is not sufficient for
`agent.run` because it cannot carry a separately authenticated model binding.

Add a dedicated transport-neutral application service with an operation shape
equivalent to:

```text
invoke_agent_run(
    caller_plugin_id,
    command_origin,
    request_payload,
    agent_provider_id,
    model_provider_id,
    model_id,
    plugin_source_roots,
    vault,
)
```

All three routing values are explicit host inputs. There is no provider default
and no model-provider default in v1.

Every generic entry point must reject `agent.run`: command preflight,
request-envelope preparation, direct invocation, prepared invocation, traced
invocation, read-only `local.cli`-subject HTTP preflight, authenticated
`local.http` preflight, and local-HTTP command composition.

No generic path may dispatch to the dedicated service because it cannot carry
the complete binding. Rejection occurs before home resolution, runtime loading,
routing, grant reads, handler lookup, generic provider-context construction,
idempotency reservation, tracing, event append, or durable mutation. Do not
broaden generic signatures with loosely typed agent metadata or put routing in
the request payload.

For HTTP, required bearer/header/body syntax checks remain first. Once a valid
capability name is available, `agent.run` is rejected before home, database,
runtime, grant, idempotency, event, relation, or lifecycle work.

No HTTP mutation route or Web Shell command is introduced by this design.

## Runtime Registration

An active first-slice provider must satisfy all of these conditions:

1. Its manifest provides `agent.run` at risk class `high`.
2. Its manifest requires `model.infer`.
3. Runtime registration provides exactly one matching handler.
4. The handler accepts request and context.
5. Runtime registration declares the exact execution profile for that provider.
6. The provider id and plugin id match the activated manifest and runtime
   descriptor.
7. No caller-supplied declaration can create or replace this profile.

The narrow runtime-owned requirement API should be equivalent to:

```text
declare_agent_run_model_requirement(
    provider_id,
    execution_profile="agent.run.single_move.model_only.v1",
)
```

Core materializes the declaration as this exact closed object:

```json
{
  "schema_id": "agent.run.runtime_requirement.v1",
  "schema_version": 1,
  "provider_id": "...",
  "provider_plugin_id": "...",
  "execution_profile": "agent.run.single_move.model_only.v1",
  "required_model_role": "agent.run.model_provider",
  "required_capability": "model.infer",
  "accepted_bound_model_callback_attempts": 1
}
```

Every string is non-empty and unpadded, the callback-attempt count is exactly
integer `1`, and unknown, missing, nullable, or differently typed fields are
invalid. Core derives the plugin id and every fixed field; provider code
supplies only the registration arguments shown above. The requirement digest
is sha256 over this object using the binding's exact canonical JSON rules.

Runtime loading fails closed for a missing, duplicate, unsupported, stale, or
mismatched declaration; a low-risk registration; a missing context-aware
handler; or a plugin that does not require `model.infer`.

The declaration names no concrete model provider or model id.

The v1 profile classifies the agent provider as an in-process strategy with no
declared direct egress or connection. Runtime loading validates that declared
contract; activation remains inert and does not inspect implementation
behavior. This is not a process sandbox: loaded Python plugin code can still
misuse ambient process APIs.

For the first-party external agentic-engine release, a separate release/trust
gate must audit the provider entry point for direct network, filesystem,
environment, vault, connection, subprocess, foreign-service, cross-plugin
import, runtime-mutation, and routing paths plus goal/prompt/model/result
logging or telemetry. That audit is compatibility and trust evidence, not
plugin activation semantics or a durable policy grant. A later isolation
boundary must replace source trust before untrusted agent providers are
supported.

## Explicit Binding

Core creates an immutable `agent.run.binding.v1` plan with two roles:

```text
agent provider  -> selected active agent.run provider
model provider  -> selected active model.infer provider
```

The closed binding object is exactly:

```json
{
  "schema_id": "agent.run.binding.v1",
  "schema_version": 1,
  "execution_profile": "agent.run.single_move.model_only.v1",
  "agent_provider": {
    "role": "agent.run.agent_provider",
    "provider_id": "...",
    "provider_plugin_id": "...",
    "capability_name": "agent.run",
    "risk_class": "high",
    "activated_manifest_digest": "sha256:..."
  },
  "model_provider": {
    "role": "agent.run.model_provider",
    "provider_id": "...",
    "provider_plugin_id": "...",
    "capability_name": "model.infer",
    "risk_class": "high",
    "activated_manifest_digest": "sha256:...",
    "provider_class": "...",
    "data_egress_class": "...",
    "connection_type_id": null
  },
  "selected_model_id": "...",
  "model_authority_scope_digest": "sha256:...",
  "runtime_requirement_digest": "sha256:..."
}
```

`connection_type_id` is null or a non-empty unpadded string. Every other
string is non-empty and unpadded. Digests use lowercase `sha256:` plus 64 hex
characters. Unknown, missing, or differently typed fields are invalid.

The binding digest is sha256 over the UTF-8 JSON encoding with ASCII escaping,
sorted object keys, no insignificant whitespace, separators `,` and `:`, and
finite JSON values only. The object contains no self-referential digest field.
It contains no goal/output content and is never caller or provider input.

The runtime requirement digest is the digest of the validated
`agent.run.runtime_requirement.v1` object materialized during loading. Both
activated manifest digests participate in the binding. An honest agent or
model manifest change invalidates the composed agent grant and requires
reauthorization. This does not prove same-version source integrity; the
release/trust gate remains.

For v1, the bound model provider must be terminal for this operation. A model
provider that declares a downstream model requirement, or is classified as
`composite_model` / `delegated`, is not eligible. This prevents a hidden second
binding chain, nested composite routing, and recursion through the agentic
engine's existing composite model adapter.

The bound model provider must also be owned by a different plugin from the
agent provider. Provider-id inequality alone is insufficient because two
provider ids from one plugin still share implementation and process authority.

The eligible model provider must have a loaded model-inference authority
descriptor. A provider with no authority declaration cannot be bound to an
agent run merely because generic `model.infer` permits test-only providers.

### Canonical Digest Golden Vectors

Independent implementations must reproduce these exact vectors using the
canonicalization rules above.

Runtime-requirement input:

```json
{
  "schema_id": "agent.run.runtime_requirement.v1",
  "schema_version": 1,
  "provider_id": "ai.example.agent.default",
  "provider_plugin_id": "ai.example.agent",
  "execution_profile": "agent.run.single_move.model_only.v1",
  "required_model_role": "agent.run.model_provider",
  "required_capability": "model.infer",
  "accepted_bound_model_callback_attempts": 1
}
```

Expected runtime-requirement digest:

```text
sha256:e3d0f7585205bbd27f4e6d81e4f9f7857c22679720089042b970d7a893339057
```

Binding input:

```json
{
  "schema_id": "agent.run.binding.v1",
  "schema_version": 1,
  "execution_profile": "agent.run.single_move.model_only.v1",
  "agent_provider": {
    "role": "agent.run.agent_provider",
    "provider_id": "ai.example.agent.default",
    "provider_plugin_id": "ai.example.agent",
    "capability_name": "agent.run",
    "risk_class": "high",
    "activated_manifest_digest": "sha256:1111111111111111111111111111111111111111111111111111111111111111"
  },
  "model_provider": {
    "role": "agent.run.model_provider",
    "provider_id": "ai.example.model.default",
    "provider_plugin_id": "ai.example.model",
    "capability_name": "model.infer",
    "risk_class": "high",
    "activated_manifest_digest": "sha256:2222222222222222222222222222222222222222222222222222222222222222",
    "provider_class": "cloud_api",
    "data_egress_class": "external_provider",
    "connection_type_id": null
  },
  "selected_model_id": "example-model-1",
  "model_authority_scope_digest": "sha256:b6b298a99b1e363db14b292bc8743f73af145aeb48fd823fa7aa9cb61ff30940",
  "runtime_requirement_digest": "sha256:e3d0f7585205bbd27f4e6d81e4f9f7857c22679720089042b970d7a893339057"
}
```

Expected binding digest:

```text
sha256:6590ac83deaa5a46349a15b686c1910e2ff1c87de6cdf297561bd77d580fc15b
```

## Authority

Admission is conjunctive. Every applicable decision must allow the operation.
Because this dedicated path does not inherit generic admission implicitly, it
must require and revalidate that the original caller is runtime-active and that
its activated manifest declares `requires: ["agent.run"]`. Failure occurs
before lifecycle creation.

### Original Caller To Composed Agent Operation

The original caller needs an active exact scoped grant for:

```text
capability_name = agent.run
risk_class = high
authority_scope_schema_id = agent.run.authority_scope.v1
```

The closed authority scope binds the entire composed operation:

```json
{
  "schema_version": 1,
  "agent_provider": {
    "provider_id": "...",
    "provider_plugin_id": "...",
    "provider_class": "in_process_strategy",
    "direct_egress_class": "none"
  },
  "execution_profile": "agent.run.single_move.model_only.v1",
  "model_authority_scope": {
    "schema_version": 1,
    "provider": {
      "provider_id": "...",
      "provider_plugin_id": "...",
      "provider_class": "..."
    },
    "model": {"model_id": "..."},
    "data_egress": {"class": "..."},
    "connection": {"connection_type_id": null}
  },
  "binding_digest": "sha256:..."
}
```

The outer schema version is exactly integer `1`; the agent provider class and
direct-egress class are exactly the two constants shown; the execution profile
is fixed; and every identity string is non-empty and unpadded. The nested model
scope must be a complete valid `model.infer.authority_scope.v1` object under
ADR-079, not a subset or alternate encoding. The binding digest uses lowercase
`sha256:` plus 64 hexadecimal characters. Unknown, missing, nullable, or
differently typed fields at any new outer level are invalid.

The agent authority digest uses the existing accepted
`scoped_authority_scope_digest` canonical JSON algorithm. For the following
input:

```json
{
  "schema_version": 1,
  "agent_provider": {
    "provider_id": "ai.example.agent.default",
    "provider_plugin_id": "ai.example.agent",
    "provider_class": "in_process_strategy",
    "direct_egress_class": "none"
  },
  "execution_profile": "agent.run.single_move.model_only.v1",
  "model_authority_scope": {
    "schema_version": 1,
    "provider": {
      "provider_id": "ai.example.model.default",
      "provider_plugin_id": "ai.example.model",
      "provider_class": "cloud_api"
    },
    "model": {"model_id": "example-model-1"},
    "data_egress": {"class": "external_provider"},
    "connection": {"connection_type_id": null}
  },
  "binding_digest": "sha256:6590ac83deaa5a46349a15b686c1910e2ff1c87de6cdf297561bd77d580fc15b"
}
```

The nested `model.infer.authority_scope.v1` object in this input has digest:

```text
sha256:b6b298a99b1e363db14b292bc8743f73af145aeb48fd823fa7aa9cb61ff30940
```

That value exactly matches the binding vector's
`model_authority_scope_digest`. The expected composed agent-authority digest
is:

```text
sha256:55ffdfe59e73aed0d97e2d49a37ee0fb6fb8147050df6f2c04df3100b9d1db70
```

A generic high-risk `agent.run` grant does not substitute for this exact scope.
This prevents a durable grant from silently authorizing a newly installed or
substituted agent provider, a different execution profile, or a different
model/provider/egress/connection combination.

Core derives the nested model scope and binding digest from loaded runtime
descriptors and explicit host selection. The grant command never accepts an
opaque caller-authored scope or digest.

The implementation may add dedicated trusted-local grant and revoke commands
backed by the existing scoped-permission service. It must not add a generic
caller-defined authority-scope command. Grant derivation requires an active
caller plugin whose manifest requires `agent.run`, an active selected agent
provider, an eligible active model provider, and the exact supported profile.

The original caller does not need to declare or request `model.infer` directly.
Requiring that would leak the agent provider's transitive implementation
dependency across the plugin boundary. The exact nested model scope expresses
the caller's consent as part of `agent.run` while keeping the capability
contract compositional.

### Agent Provider To Bound Model

The selected agent provider plugin needs its own active exact
`model.infer.authority_scope.v1` grant for the same bound model scope.

The manifest's `requires: ["model.infer"]` declaration expresses dependency
intent only. It is not a permission grant.

The exact composed caller grant and exact provider model grant are the complete
permission set for this profile. Additional generic unscoped `agent.run` or
`model.infer` grants are neither required nor sufficient substitutes.

### Runtime Mutation Authority

The provider receives no generic runtime mutation authority. Core's admitted
agent-run host creates and transitions only the lifecycle it generated for the
current invocation. No `job.write`, `run.write`, `move.write`, or generic
runtime capability is introduced.

All authority and route decisions are validated before lifecycle creation,
then revalidated after initialization immediately before handler execution. A
known failed post-initialization check invokes no provider and enters failure
closure as `agent_authority_denied`. The caller's exact composed-agent grant and
the agent provider's exact model grant are both revalidated again before the
bound model attempt so revocation between preparation and invocation fails
closed.

## Restricted Provider Context

The first slice uses a distinct `AgentRunProviderInvocationContext` type. It
may reuse the internal revocable operation-scope mechanism, but it must not
subclass, wrap, or expose the existing generic `ProviderInvocationContext` in a
way that leaves `require_default_connection(...)` reachable.

The agent-run context exposes exactly:

```text
operation_binding_context
invoke_bound_model_inference(payload)
```

The immutable plugin-visible binding context contains only the schema version,
execution profile, and binding digest. The host retains provider identity,
model identity, lifecycle ids, grants, trace state, and controller state.

The bound callback accepts a narrowed model request:

- `schema_version`, `input`, optional `generation`, and optional empty
  `metadata` follow `model.infer.request.v1`;
- the provider must not supply a `model` field;
- Core injects the bound `requested_model_id` before typed validation and
  downstream invocation;
- any routing or model override attempt consumes the one call budget and
  fails the operation.

The callback returns only the existing sanitized bound-model result. Core
retains the full traced invocation result for provenance validation.

The context does not expose connection lookup for the first profile. The agent
provider has no first-slice connection contract and must not gain secret access
incidentally from the generic provider context.

All callbacks share one thread-affine operation scope. Handler return or raise
atomically revokes the scope and freezes the controller snapshot used for
terminalization. Retained contexts, callbacks, or derived connection-like
objects cannot perform later host operations. A callback attempt while the
scope is active but from another thread, reentrantly, or after an accepted call
poisons the operation. A post-revocation attempt is denied without host work
and cannot retroactively alter an in-progress or terminal outcome.

## Cardinality Controller

Core owns a per-operation controller. Its first callback invocation consumes
the only attempt before payload validation or downstream work.

The operation fails when the provider:

- never calls the callback;
- calls it more than once;
- supplies a model or routing override;
- supplies an invalid narrowed model request;
- attempts a nested, reentrant, or cross-thread invocation while the scope is
  active;
- ignores a non-successful child result and returns success.

Merely retaining an object is not observable. Attempted use after the atomic
revocation boundary returns a fixed denied result, performs no provider or
storage work, and does not add a failure predicate to the frozen controller
snapshot.

Core does not reinvoke either provider after any failure. Provider retries and
host retries are both out of scope.

The cardinality guarantee covers callback acceptance and one selected model
handler invocation. Same-process Core cannot prove how many transport attempts
a model provider performs internally; providers with hidden retries remain
outside an exactly-once claim and must declare their own behavior separately.

## Host-Owned Lifecycle

Admission and complete binding happen before durable lifecycle creation. A
denied, invalid, ambiguous, unavailable, or unbound request creates no Job,
Run, Move, or agent-run lifecycle event.

Pre-lifecycle result policy is exact:

- `command_denied` and `payload_invalid` append no trace and preserve no-home
  short-circuiting;
- trace-eligible `not_routed`, `admission_denied`, and `handler_missing` may
  append one ordinary best-effort content-free outer trace through the
  dedicated command, but create no lifecycle and invoke no provider;
- initialization failure with typed known rollback returns `unavailable`,
  exposes no rolled-back lifecycle ids, may trace best effort, and invokes no
  provider; and
- initialization commit-dispatch uncertainty returns `outcome_unknown`,
  exposes allocated lifecycle ids, appends no later trace, and performs no
  provider invocation or compensating mutation.

After admission, Core performs one initialization transaction in this order:

```text
create Job(queued)
transition Job(running)
create Run(queued)
transition Run(running)
create Move(pending, sequence=1)
transition Move(running)
commit
```

Core uses the existing `RuntimeService.*_in_current_transaction` methods. It
does not hold a SQLite transaction open while plugin or model code executes.

A transaction-scope assertion is mandatory. Every participating
`*_in_current_transaction` operation must receive or validate the same active
host-created scope. Missing, inactive, or mismatched scope fails closed; method
naming is not evidence of atomicity. Fallback terminalization is allowed only
after a typed known rollback. Commit-dispatch uncertainty returns
`outcome_unknown`.

Actor identity is host-injected:

- Job creation and every Job transition use the original caller plugin id;
- Run and Move creation and every Run/Move transition use the selected agent
  provider plugin id;
- model-attempt intent and failure-closure events use the selected agent
  provider plugin id;
- the relation-created source event uses source `kernel.relations` and the
  selected agent provider plugin id;
- the outer capability trace uses source `kernel.capabilities.invocation` and
  the original caller plugin id.

For these events, `actor_id` identifies the accountable principal whose
admitted operation caused the fact, not the code that directly wrote the row.
Core is always the direct mutator. Using the agent provider plugin as the Run
and Move actor does not grant that plugin a transition API or imply that it
performed the storage mutation.

The Job payload is exactly:

```json
{
  "schema_id": "agent.run.job_metadata.v1",
  "schema_version": 1,
  "agent_run_invocation_id": "...",
  "caller_plugin_id": "...",
  "agent_provider_id": "...",
  "agent_provider_plugin_id": "...",
  "execution_profile": "agent.run.single_move.model_only.v1",
  "binding_digest": "sha256:...",
  "agent_authority_scope_schema_id": "agent.run.authority_scope.v1",
  "agent_authority_scope_digest": "sha256:...",
  "payload_persisted": false,
  "response_data_persisted": false
}
```

The Move payload is exactly:

```json
{
  "schema_id": "agent.run.move_metadata.v1",
  "schema_version": 1,
  "agent_run_invocation_id": "...",
  "agent_provider_id": "...",
  "agent_provider_plugin_id": "...",
  "model_provider_id": "...",
  "model_provider_plugin_id": "...",
  "selected_model_id": "...",
  "execution_profile": "agent.run.single_move.model_only.v1",
  "binding_digest": "sha256:...",
  "model_authority_scope_schema_id": "model.infer.authority_scope.v1",
  "model_authority_scope_digest": "sha256:...",
  "payload_persisted": false,
  "response_data_persisted": false
}
```

Every listed string is non-empty and unpadded. Both schema versions are the
integer `1`; both persistence flags are exactly `false`; digests match the
canonical lowercase sha256 form. Unknown, missing, nullable, or differently
typed fields are invalid. These payloads never contain the goal, prompt, model
input, model output, provider result, tool data, secrets, connection values, or
exception text.

Before terminalization, a strict lifecycle reader must find exactly one Job for
the agent invocation id, exactly one Run for that Job, exactly one sequence-1
Move for that Run, and exactly the six expected creation/running events. It
validates event types, `kernel.runtime` sources, actors, order, fixed job/move
types, parent links, states, and every closed metadata field against the
controller. Missing, duplicate, malformed, skipped, or contradictory rows or
events prevent success. Selecting a latest convenient row is forbidden.

## Model Attempt Provenance

After the first callback consumes its attempt budget, validates the narrowed
request, and revalidates authority, Core appends this metadata-only intent
before calling the model path:

```text
kernel.agent.move.model_inference.intent_recorded
```

Core first prepares the child invocation without executing it so the host child
invocation id is known. The intent source is exactly `kernel.agent.runtime`,
its actor is the selected agent provider plugin, and its payload is exactly:

```json
{
  "schema_id": "agent.run.model_inference_intent.v1",
  "schema_version": 1,
  "agent_run_invocation_id": "...",
  "child_model_invocation_id": "...",
  "job_id": "...",
  "run_id": "...",
  "move_id": "...",
  "caller_plugin_id": "...",
  "agent_provider_id": "...",
  "agent_provider_plugin_id": "...",
  "model_provider_id": "...",
  "model_provider_plugin_id": "...",
  "selected_model_id": "...",
  "execution_profile": "agent.run.single_move.model_only.v1",
  "binding_digest": "sha256:...",
  "agent_authority_scope_schema_id": "agent.run.authority_scope.v1",
  "agent_authority_scope_digest": "sha256:...",
  "model_authority_scope_schema_id": "model.infer.authority_scope.v1",
  "model_authority_scope_digest": "sha256:...",
  "request_schema_id": "model.infer.request.v1",
  "response_schema_id": "model.infer.response.v1",
  "payload_persisted": false,
  "response_data_persisted": false
}
```

The string, version, digest, boolean, and closed-field rules are identical to
the Job/Move metadata rules. The payload contains no model input. If child
preparation or intent recording fails, Core does not call the model provider.

The child invocation then runs in a strict model-fact mode. Success requires
exactly one canonical model-started event, exactly one canonical model-terminal
event, and exactly one canonical capability-trace event for the captured child
invocation id. The ordinary best-effort terminal-event behavior is not
sufficient for an `agent.run` completion.

This is a narrow strict-child extension to ADR-080. Ordinary standalone
`model.infer` semantics remain unchanged. The strict agent child must expose
transactionally verifiable started and terminal event identities and prevents
agent completion for missing, duplicate, malformed, contradictory, or
commit-uncertain child facts.

The relation type is:

```text
core.move.attempted_model_inference
```

Its exact participants are:

```text
position 1: role=move, target_type=move, target_id=<current Move id>
position 2: role=model_inference_intent_event, target_type=event,
            target_id=<Move/model intent event id>
position 3: role=model_invocation_started_event, target_type=event,
            target_id=<exact child model-started event id>
position 4: role=model_invocation_terminal_event, target_type=event,
            target_id=<exact child model-terminal event id>
position 5: role=model_inference_trace_event, target_type=event,
            target_id=<exact child capability trace event id>
```

Core, not provider code, creates the relation. The source event and relation id
are host-generated.

Before relation creation, Core validates all of the following from durable
storage:

- the Move exists, belongs to the current Run, has sequence `1`, and is
  `running`;
- the intent event exists, has the canonical type/source/actor, and exactly
  matches the current lifecycle, immutable binding, and authority scopes;
- exactly one started and one terminal model event exist for the child
  invocation id;
- the model events have canonical types, sources, actors, provider/model
  identities, schema ids, authority scope, and content-persistence flags;
- the trace event exists and matches the traced result's id and sequence;
- the event type and source are the canonical capability-trace values;
- the event actor is the selected agent provider plugin;
- its caller is the selected agent provider plugin;
- its capability and selected capability are `model.infer`;
- requested and selected provider identities equal the immutable model binding;
- its invocation id equals the controller's captured child invocation id;
- payload and response data persistence flags are false;
- durable pre-relation order is Move-running event, intent, model started,
  model terminal, then capability trace;
- strict reads found no duplicate, malformed, skipped, or contradictory child
  facts and the Job has exactly one Run with exactly one sequence-1 Move;
- no existing `core.move.attempted_model_inference` relation touches the Move
  or any of the four child events, and none of those child events is already
  linked to another Move.

Strict lookup must fail on malformed or duplicate facts. It must not reuse a
projection that silently skips malformed events or chooses the latest matching
event. A generic trace with matching provider ids is not enough if the model
facts are missing or contradictory.

A completed Move without this relation is forbidden. After successful terminal
commit, strict readback requires exactly one canonical relation for the Move
and exactly one outer `agent.run` trace for the parent invocation id, plus the
exact completed three-event terminal lifecycle suffix. Duplicate or alternate
contract relations, traces, or terminal lifecycle events are invalid even when
one canonical-looking record exists.

The source-catalog steward for the accepted `agent.run.*.v1`
schemas/roles/profile/types,
`kernel.agent.move.model_inference.intent_recorded`,
`kernel.agent.run.failure_closed`, and
`core.move.attempted_model_inference` is the source-only first-party contract
plugin `ai.branespace.core.agent_runtime`, declared at
`plugins/core.agent_runtime/plugin.json`.

Its manifest declares both event types and the relation type, but not
`provides: agent.run`. It has no runtime entrypoint or provider handler and is
not installed, enabled, activated, or runtime-loaded as an `agent.run`
prerequisite. Its declarations grant no write authority. Exact capability
package stewardship is deferred because the provider-handler result and public
response are distinct and the general profile is not yet accepted.

Stewardship grants neither runtime authority nor exclusive authorship. The
accepted v1 authority policy, not ownership, makes the Core agent-run host the
only admitted durable-fact author. A future author needs a separately accepted
profile and authority decision.

The relation uses schema version `1`. The five roles, target types, positions,
and uniqueness rule are its compatibility contract. Changing participant
semantics requires a new schema version and an accepted architecture decision.
Other plugins may consume the contracts under ADR-064 compatibility rules.

## Terminal Transactions

### Terminalization Eligibility

Strict inspection partitions the operation before either terminal path:

1. A **canonical running prefix** has exactly one linked Job/Run/Move, all
   three rows in `running`, exactly the six accepted initialization lifecycle
   events, no terminal lifecycle event, and no outer trace, failure-closure
   event, or contract relation touching the current facts.
2. A **closure-eligible operational failure** has that canonical parent prefix
   but a post-initialization authority, controller, provider, bound-child, or
   known-rolled-back success-write fault. A deterministically missing,
   duplicate, malformed, or contradictory previously committed intent or
   captured-child fact is `bound_model_provenance_invalid`; no invalid fact may
   enter a relation.
3. **Structural parent corruption** includes malformed or duplicate lifecycle
   rows/events, an unexpected terminal row state or lifecycle event, a
   preexisting outer trace or failure-closure event, or a preexisting, foreign,
   or reused contract relation touching the Move or child facts.

Only the first two categories may enter host terminalization. Structural parent
corruption returns `unavailable` with fixed sanitized reason
`agent_lifecycle_invalid`; Core appends no canonical-looking replacement,
performs no further mutation, and leaves strict restart inspection to report
the durable defect. Commit-dispatch uncertainty is `outcome_unknown`, not
structural corruption or known failure.

### Success

After provider-result and child-success validation, Core performs one terminal
transaction:

Before any write, strict current-transaction reads require zero outer
`agent.run` traces and zero failure-closure events for the parent invocation,
zero terminal lifecycle events, the canonical running prefix, and zero
preexisting contract relations touching the Move or child facts.

```text
validate durable child facts
create core.move.attempted_model_inference relation
append the outer agent.run capability trace as succeeded
transition Move(running -> completed) and append kernel.move.state_changed
transition Run(running -> completed) and append kernel.run.state_changed
transition Job(running -> completed) and append kernel.job.state_changed
commit
read back relation, outer trace, all three terminal states, and terminal events
synthesize public response
```

Relation creation, the content-free outer trace, and all completed states are
atomic with exactly three ordered state-change events from `running` to
`completed`: Move then Run then Job. Together with initialization, strict
success has exactly nine lifecycle events with exact types, `kernel.runtime`
sources, actors, links, payloads, and order. This requires a
current-transaction capability-trace append helper; the generic
post-invocation best-effort wrapper is insufficient.

The complete success-side event order after the child capability trace is the
relation-created source event, outer successful agent trace, Move-completed
event, Run-completed event, then Job-completed event. Pre-relation validation
checks only facts that already exist; strict post-commit readback checks this
complete suffix.

A closure-eligible provider or child validation fault enters failure closure.
A known-rolled-back relation or outer-success-trace write fault uses
`agent_terminal_provenance_failed`; a known-rolled-back completed transition or
terminal lifecycle-event fault uses `agent_terminalization_failed`. Structural
parent corruption never enters closure.

Once commit dispatch begins, uncertainty follows the dedicated
`outcome_unknown` rules below.

### Failure

Provider exception, invalid provider result, zero or multiple callback calls,
child denial, child failure, child invalid response, authority revocation, or
provenance failure makes the Move, Run, and Job fail.

Every valid terminal failure includes exactly one closed metadata-only
`kernel.agent.run.failure_closed` event from `kernel.agent.runtime`, with the
selected agent provider plugin as actor. Its payload is exactly:

```json
{
  "schema_id": "agent.run.failure_closure.v1",
  "schema_version": 1,
  "agent_run_invocation_id": "...",
  "job_id": "...",
  "run_id": "...",
  "move_id": "...",
  "caller_plugin_id": "...",
  "agent_provider_id": "...",
  "agent_provider_plugin_id": "...",
  "model_provider_id": "...",
  "model_provider_plugin_id": "...",
  "selected_model_id": "...",
  "execution_profile": "agent.run.single_move.model_only.v1",
  "binding_digest": "sha256:...",
  "agent_authority_scope_digest": "sha256:...",
  "model_authority_scope_digest": "sha256:...",
  "failure_reason_code": "...",
  "model_intent_recorded": false,
  "model_relation_recorded": false,
  "outer_trace_recorded": false,
  "payload_persisted": false,
  "response_data_persisted": false
}
```

The accepted `failure_reason_code` values are exactly:

```text
bound_model_cardinality_violated
bound_model_not_attempted
bound_model_authority_denied
bound_model_request_invalid
bound_model_unavailable
bound_model_provenance_invalid
bound_model_response_invalid
bound_model_failed
agent_authority_denied
agent_provider_failed
agent_provider_result_invalid
agent_terminal_provenance_failed
agent_terminalization_failed
```

The activation predicate for each code is exact:

| Code | Predicate |
| --- | --- |
| `bound_model_cardinality_violated` | While the handler scope is active, a second callback, reentrant callback, or cross-thread callback is attempted. |
| `bound_model_not_attempted` | The agent handler returns normally with zero callback attempts and no earlier controller or provider fault. |
| `bound_model_authority_denied` | Immediate pre-child authority revalidation is known denied or revoked after the first callback is accepted. |
| `bound_model_request_invalid` | The first active-scope callback supplies a malformed narrowed request or any model/routing override. |
| `bound_model_unavailable` | Child preparation, child routing/readiness, or initial pre-call intent persistence has a typed known failure or rollback before model-handler invocation. |
| `bound_model_provenance_invalid` | A previously committed intent or required child started, terminal, or trace fact has a typed known persistence failure or is deterministically missing, duplicate, malformed, contradictory, wrong-scope, or wrong-identity while the parent prefix remains canonical. |
| `bound_model_response_invalid` | The child reports success but its response contract is invalid, with otherwise canonical child facts. |
| `bound_model_failed` | The child has a known non-success result not classified by an earlier bound-model predicate, with otherwise canonical child facts. |
| `agent_authority_denied` | After initialization and before the agent handler, caller activity/requirement, route identity, composed caller authority, or provider model authority has a known failed revalidation. |
| `agent_provider_failed` | The agent handler raises; this includes a raise before any callback unless a higher-precedence controller or child predicate also applies. |
| `agent_provider_result_invalid` | The handler returns normally after one successful child attempt but its provider result is invalid. |
| `agent_terminal_provenance_failed` | An otherwise successful operation with a canonical pre-write state has a typed known rollback while creating or strictly validating the relation or outer success trace. |
| `agent_terminalization_failed` | An otherwise successful operation with a canonical pre-write state has a typed known rollback while writing a completed transition or its lifecycle event. |

When multiple predicates are true, the durable code uses exactly the displayed
order as precedence. A handler raise before any callback is therefore
`agent_provider_failed`, not `bound_model_not_attempted`; post-revocation use is
not a predicate. Intent persistence failure is `bound_model_unavailable`;
a deterministically invalid previously committed intent and
started/terminal/trace persistence failure are
`bound_model_provenance_invalid`; a failed post-initialization pre-handler check
is `agent_authority_denied`; and relation, outer-trace, and completed-transition
failures use the final two codes as partitioned above. Commit-dispatch
uncertainty always uses `outcome_unknown` instead of a reason code. Structural
parent corruption follows the no-mutation eligibility rule and is not a
failure-closure predicate.

The string, version, digest, and persistence rules match the other durable
agent schemas. The three record flags are booleans that must exactly match the
resulting durable shape after closure commit. `model_intent_recorded` refers to
the exact strictly validated intent fact committed before provider execution.
`model_relation_recorded` and `outer_trace_recorded` refer to facts committed
atomically by the closure transaction. `model_relation_recorded=true` requires
both `model_intent_recorded=true` and `outer_trace_recorded=true`. The payload
contains no raw reason, exception, goal, prompt, input, or output.

Before each failure-closure attempt, strict current-transaction reads require
the canonical running prefix, zero terminal lifecycle events, zero outer
`agent.run` traces, and zero failure-closure events for the parent invocation.
The preferred attempt also requires zero preexisting contract relations
touching the Move or child facts. Transaction rollback must restore those zero
counts before a degraded fallback is attempted.

When valid child facts exist, Core first attempts to record the attempted model
relation. Failure-state persistence must not depend on that relation: if
relation recording fails, Core performs a separate failure transaction so the
lifecycle does not remain `running` merely because relation storage is
unavailable.

The failure transaction performs:

```text
append the outer agent.run capability trace as failed
append kernel.agent.run.failure_closed
transition Move(running -> failed) and append kernel.move.state_changed
transition Run(running -> failed) and append kernel.run.state_changed
transition Job(running -> failed) and append kernel.job.state_changed
commit
```

Among facts present in an accepted failure shape, durable order is optional
relation-created source event, optional outer failed agent trace, the mandatory
failure-closure event, Move-failed event, Run-failed event, then Job-failed
event. Pre-write validation checks only existing facts; strict post-commit
readback checks the applicable complete suffix.

The preferred failure closure records any valid attempted-model relation, the
outer failed trace, the failure-closure event, all failed states, and exactly
three ordered `running`-to-`failed` lifecycle events atomically. If relation
creation fails, retry closure without the relation. If the generic outer trace
cannot be created, the accepted degraded shape is exactly one failure-closure
event plus all three failed states and all three failed state-change events in
one transaction. A state-only terminal failure is forbidden.

If the failure-closure event or any state transition cannot commit, the
lifecycle remains running/incomplete and the application returns failure or
`outcome_unknown` as appropriate. It must not fabricate a terminal failed
shape. Every fallback remains failure-only and never reinvokes a provider.
Fallback is allowed only after a known rollback. Once a failure-closure commit
begins, acknowledgement loss returns `outcome_unknown`; Core does not attempt a
second closure against possibly failed terminal rows.

The only valid failed durable shapes are:

1. canonical child relation, outer failed trace, one failure-closure event,
   all three failed states, and all three failed state-change events;
2. no child relation, outer failed trace, one failure-closure event, and all
   three failed states and failed state-change events; or
3. no child relation or outer trace, one failure-closure event declaring those
   absences, all three failed states, and all three failed state-change events.

Strict readback requires exactly the trace count and relation count declared by
the closure event, exactly one failure-closure event, exactly three ordered
failed state-change events, and exactly nine lifecycle events overall. Any
duplicate, malformed, contradictory, or undeclared outer terminal fact makes
inspection invalid; it is never ignored in favor of a latest record. Invalid
intent or child facts may justify `bound_model_provenance_invalid` but may not
enter the relation.

Failure reasons returned to the caller are fixed and sanitized. Raw provider,
database, vault, or exception details are not copied into runtime payloads or
public response data.

## Outcome Unknown

Commit-acknowledgement loss after dispatch of initialization, model intent,
strict model-started, model-terminal, child-trace, success-terminal, or
failure-terminal transactions returns the non-durable application state
`outcome_unknown`. Terminal readback failure after commit does the same.

If uncertainty occurs before the model side effect, Core does not call the
model provider. If it occurs after provider execution, Core performs no later
closure. It performs no compensating transition, retry, or provider
reinvocation against possibly committed facts.

The result exposes allocated Job/Run/Move ids once initialization reached
commit dispatch and the child invocation id once child preparation occurred.
It returns no transient provider output, even when output was computed, because
v1 does not persist recoverable output. A fresh-process inspector resolves the
durable state. `outcome_unknown` is never rewritten as known failure and has no
successful response envelope.

## Crash Semantics

The external model side effect cannot be atomic with SQLite. V1 therefore
defines explicit crash windows instead of implying exactly-once behavior:

| Crash point | Durable result |
| --- | --- |
| Before initialization commit | No agent runtime rows or lifecycle events |
| After initialization commit, before model intent | One running Job/Run/Move |
| After model intent, before model started | Running lifecycle plus durable intent; no evidence the provider ran |
| After model started, before model terminal | Running lifecycle; external outcome may be unknown |
| After model terminal, before child trace | Running lifecycle plus model outcome; trace provenance incomplete |
| After child trace, before terminal commit | Running lifecycle plus complete child facts; no completed Move |
| During rolled-back terminal transaction | Running lifecycle; no partial completed chain |
| After successful terminal commit | Complete relation, outer trace, all three completed states, and the exact three-event completed suffix |
| After failure terminal commit | One accepted failed durable shape, including failure-closure event, all three failed states, and the exact three-event failed suffix |
| Commit acknowledgement or readback lost | Caller receives `outcome_unknown`; Core performs no further mutation or reinvocation |

V1 does not recover, resume, retry, cancel, lease, or automatically fail stale
running rows. Those rows are durable evidence of an interrupted operation and
must remain inspectable after restart. A later recovery ADR must define how to
distinguish, claim, reconcile, and terminalize them.

No success response is emitted before terminal commit and readback. Loss of
commit acknowledgement may leave durable success while the caller is
uncertain; v1 does not retry or reinvoke to resolve that uncertainty.

## Output Ownership And Inspection

Provider output is transient strategy output. Core validates and returns it but
does not persist it in the first slice.

Goals, prompts, model inputs/outputs, provider results, tools, secrets,
connection values, and raw failures are excluded from rows, events, relations,
traces, diagnostics, and Core logs.

The durable authority is:

- runtime tables and runtime events for lifecycle identity and state;
- the Move/model intent, strict model invocation events, and child capability
  trace for the model attempt;
- `core.move.attempted_model_inference` for exact causal linkage;
- the outer content-free `agent.run` capability trace for terminal invocation
  status;
- the agent failure-closure event for every valid failed durable shape;
- scoped permission events and rows for authority.

Existing runtime read projections are sufficient to inspect Job, Run, and Move
identity and state after restart. The first slice adds no agent dashboard,
output table, run brane, artifact, conversation message, or content projection.

Persisting output later requires an explicit owner such as an artifact or
message brane and its own provenance relation. Runtime payloads must not become
an accidental content store.

The Move/model relation proves an attempted exact bound invocation. It does not
prove that returned agent text is semantically derived from model output.

## Package Boundary

The implementation belongs in these existing architectural layers:

- `kernel/domain`: closed schemas, binding canonicalization, profile/cardinality
  rules, lifecycle validity, terminal-shape rules, relation participants, and
  pure provenance validators;
- `kernel/services`: generic RuntimeService primitives plus reusable
  port-driven agent validation services;
- `app/services`: adapter, runtime-descriptor, permission-read, transaction,
  callback, and kernel-rule orchestration plus inspection DTO composition;
- `data_layer/sqlite`: existing runtime, event, relation, permission, and
  transaction adapters only;
- `app/services/plugin_runtime`: narrow profile declaration and runtime-provider
  validation;
- `plugins/core.agent_runtime/plugin.json`: inert source-catalog stewardship for
  schema/profile/type identities, agent events, and relation, without a source
  provision claim.

The application layer also needs narrowly scoped helpers that do not currently
exist:

- a distinct agent-run provider context sharing only operation-scope
  revocation;
- strict current-transaction model-fact lookup returning exact started and
  terminal events and rejecting malformed or duplicate facts;
- current-transaction capability-trace append;
- exact Job-to-Run-to-Move cardinality reads;
- closed Job/Move metadata builders and parsers;
- a contract-specific Move/model relation validator and writer;
- a restart inspector that reports malformed or contradictory facts instead of
  selecting a convenient latest record.

The current transaction abstraction cannot prove scope identity, so a narrow
active-scope assertion/token is an implementation prerequisite, not an
optional fallback.

Application services must not own or weaken domain rules. Provider goal
interpretation, prompt construction, and output interpretation remain plugin
behavior.

The kernel must not import plugin code or application services. The plugin must
not import Core app services, runtime stores, SQLite adapters, or another
plugin.

No migration or new table is required.

## Future Profile Compatibility

This single-Move model-only profile is a proof slice, not an architectural
limit on the agentic engine. Future accepted profiles may introduce multiple
Moves, child or peer agents, typed tools, memory, computer resources, workers,
continuation, and recovery without changing this profile.

Concrete agent strategies, memory strategies, tools, and computer-resource
providers remain independently replaceable plugins. Core owns only stable
versioned contracts, typed role and binding semantics, risk and authority,
durable lifecycle/provenance, operation revocation, and strict inspection.
Provider-specific configuration, credentials, SDK/CLI use, resource lifecycle,
retrieval/ranking policy, planning, and orchestration remain outside the
kernel.

The scratch engine's `ComputerResourceProvider`,
`ComputerResourceRegistry`, memory input seam, and similar Python protocols or
abstract interfaces are valid engine-local ports. They are not by themselves
Branespace capabilities, permissions, routes, or kernel APIs. A Branespace
plugin adapter may populate them only from host-resolved operation bindings;
Core must not import or structurally depend on the scratch package.

An adapter may materialize an operation-scoped engine-local registry containing
only the finite providers already selected for typed roles. That registry is a
private adapter object, not active-provider discovery or authority.

Every future agent profile must define a finite typed role set with explicit
multiplicity, exact provider/plugin/capability selection, risk, authority,
operation lifetime, revocation, and causal provenance. It must not expose the
host's active provider registry, an unbounded engine-local registry, generic
capability invoker, service locator, provider-specific request/configuration
fields, hidden defaults, or private cross-plugin calls. A multi-agent
parent/child or peer edge is a durable causal relation between admitted
operations, not an implementation dependency.

## Rejected Alternatives

### Expand Composite `model.infer`

Rejected by ADR-115. Model-like transformation and durable agent execution are
different authority and lifecycle contracts.

### Provider-Facing Runtime Mutation Handle

Rejected for v1. Fixed host-owned lifecycle is sufficient and has less
authority, less API surface, and fewer cross-run hazards.

### Generic `context.invoke_capability(...)`

Rejected. It would erase explicit role binding, capability-specific authority,
cardinality, response validation, and provenance.

### Provider-Only Agent Authority Scope

Rejected. A grant covering only the agent provider and profile could be reused
with a different model or egress path. The exact composed model scope and
binding digest belong in the caller's `agent.run` authority.

### Direct Caller `model.infer` Grant

Rejected for this boundary. It would force an `agent.run` consumer to declare
the provider's transitive `model.infer` dependency. The composed agent scope
records exact caller consent while the agent provider independently holds the
actual model capability grant.

### Caller- or Provider-Supplied Durable Ids

Rejected. Every Job, Run, Move, event, trace, and relation identity is generated
by the owning Core store or service.

### Composite Model As The Bound Model

Rejected for v1. It would introduce another model role and hidden multi-hop
execution beyond the fixed profile.

### Same-Plugin Model Provider

Rejected for v1 even when provider ids differ. Shared plugin implementation
authority makes the leaf-model boundary and source audit ambiguous.

### One Transaction Around Provider Execution

Rejected. Holding a local write transaction across plugin or network work
creates lock, reentrancy, and crash behavior that SQLite cannot make atomic
with the external side effect.

## Explicit Non-Goals

For this profile, this design does not accept the following behavior. These
exclusions do not prohibit a later versioned profile accepted by a separate
decision:

- tools or tool-call parsing as executed behavior;
- a second model call or Move;
- retries, reflection, planning loops, or configurable step counts;
- timeout policy;
- streaming;
- cancellation;
- workers, leases, heartbeats, queues, or background continuation;
- crash recovery or reconciliation;
- idempotent replay or exactly-once external effects;
- nested agents or child runs;
- provider-selected model/provider routing;
- model composites inside the bound role;
- untrusted or sandboxed agent providers;
- provider Job/Run/Move mutation;
- generic runtime, event, relation, or capability handles;
- prompt, goal, output, tool, secret, or connection-value persistence;
- a run brane, output artifact, or conversation integration;
- a migration or new table;
- an HTTP mutation surface, Web Shell control, or product UI;
- multimodal input or output.

## Core Acceptance Matrix

Core implementation is incomplete until tests prove all of the following.

### Contract And Registration

- only `kernel.agent_runs.invoke` from host-supplied `local.cli` reaches agent
  preparation, and grant/revoke use their exact dedicated command names;
- every other origin denies before payload, home, runtime, grant, context,
  persistence, or provider work;
- request and provider-result validators reject unknown fields and malformed
  blocks;
- the public response validator accepts only host ids and the ordered,
  validated non-empty provider-result block array;
- Job, Move, model-intent, and failure-closure validators enforce every exact
  field, type, schema id/version, digest, boolean, and failure reason code;
- request routing, tool, lifecycle-id, and model-id fields are rejected;
- runtime loading requires high risk, manifest `model.infer` dependency,
  one context-aware handler, and one exact profile declaration;
- the runtime requirement is materialized and digested from the exact closed
  `agent.run.runtime_requirement.v1` object;
- independent canonicalization reproduces the complete accepted chained golden
  digest set;
- stale, duplicate, low-risk, caller-supplied, or mismatched declarations fail
  closed;
- the source-catalog steward declares the accepted capability, events, and
  relation without becoming an activation or runtime prerequisite;
- Core imports no scratch-engine module or concrete memory/computer-resource
  provider, and the v1 request/context exposes no memory, tool, computer, or
  child-agent role;
- the provider context has no connection, secret, generic capability, runtime,
  event, relation, or database API;
- every named generic preparation/invocation/tracing/preflight/HTTP path rejects
  `agent.run` before runtime loading, context construction, tracing,
  idempotency reservation, or lifecycle writes.

### Binding And Authority

- agent provider, model provider, and model id are all explicit;
- binding canonicalization includes exact provider roles, activated manifest
  digests, leaf model authority metadata, and runtime requirement digest;
- an honest provider manifest change invalidates composed authority and
  requires reauthorization;
- the original caller is active and declares `requires: ["agent.run"]` at
  grant derivation, preparation, and invocation revalidation;
- missing or ambiguous bindings create no lifecycle rows;
- same-plugin, composite, and downstream model providers are rejected;
- a generic agent grant cannot replace exact agent authority;
- the caller's exact agent scope binds the agent provider, profile, complete
  model authority scope, and binding digest without requiring a transitive
  `model.infer` manifest dependency;
- the agent provider independently requires the exact model scope;
- revoking any grant before execution prevents the model attempt, and a known
  post-initialization pre-handler denial closes as `agent_authority_denied`;
- payload/provider override and binding-digest injection are rejected.

### Lifecycle And Cardinality

- successful execution creates exactly one Job, one Run, and one sequence-1
  Move with fixed types and metadata keys;
- initialization is atomic and precedes provider execution;
- every transaction-composable mutation validates one matching active
  transaction scope, and fallback requires typed known rollback;
- strict finalization requires exactly one Job for the invocation and all six
  canonical creation/running events with exact actors, sources, order,
  metadata, links, and states;
- the provider has no runtime mutation method or lifecycle ids;
- zero calls, two active-scope calls, invalid calls, and active-scope
  cross-thread or reentrant calls fail the operation;
- handler return/raise atomically freezes and revokes the controller, and every
  post-revocation callback attempt is denied without provider/storage work or
  retroactive outcome change, including after terminal commit;
- exactly one downstream model handler invocation occurs;
- neither agent nor model provider is reinvoked during failure handling.

### Provenance And Terminal State

- model intent is durable before the provider side effect;
- success requires exactly one started event, terminal event, child trace, and
  five-participant Move/model relation;
- strict agent-child fact requirements do not change ordinary standalone
  `model.infer` terminal-fact semantics;
- forged, duplicate, malformed, missing, stale, cross-run, wrong-actor,
  wrong-provider, wrong-model, wrong-order, wrong-state, or content-bearing
  intent or child facts are rejected;
- no child fact or Move can already participate in another contract relation;
- success and failure closure both require the canonical running prefix, zero
  terminal lifecycle events, zero preexisting outer traces, and zero
  failure-closure events before terminal writes;
- structural parent corruption returns sanitized `agent_lifecycle_invalid`,
  appends no replacement fact, and performs no further mutation, while invalid
  captured-child facts remain closure-eligible provenance failures only when
  the parent prefix is canonical and no relation reuses them;
- relation failure cannot produce a completed Move, Run, or Job;
- completed terminal states, their three ordered state-change events, relation
  creation, and the outer successful trace are atomic;
- provider, child, response, authority, and provenance failures produce a
  failed lifecycle with exactly one failure-closure event and three ordered
  failed state-change events when failure persistence is available;
- every accepted degraded failure shape is distinguishable after restart;
- tests independently activate every failure-code predicate, including initial
  intent persistence, committed-intent corruption, child preparation,
  started/terminal/trace persistence, post-initialization authority denial,
  pre-callback handler raise, relation, outer-trace, and completed-transition
  failures, then verify the accepted deterministic precedence for simultaneous
  predicates;
- failure-closure flags match the resulting durable shape, including a
  previously committed intent and relation/outer trace facts committed by the
  closure transaction;
- strict readback enforces the exact relation, outer-trace, and closure-event
  counts declared by the terminal shape plus exactly nine lifecycle events and
  the exact three-event terminal suffix;
- initialization, intent, child-fact, or terminal commit uncertainty returns
  `outcome_unknown` with only allocated ids and without later closure,
  transient output, retry, or provider reinvocation;
- no successful response precedes terminal readback.

### Confidentiality And Restart

- goal, prompt, model input/output, provider result, secrets, and exception
  details do not appear in runtime payloads, events, relations, traces, or logs;
- success and every modeled failure remain inspectable after a fresh process
  restart;
- interrupted running states are inspectable and never reported as completed;
- a second invocation gets distinct identities and cannot reuse the first
  operation's context, trace, relation, or authority object.

The focused matrix is additive to the complete Core suite, architecture tests,
Ruff checks, formatting check, and `git diff --check`.

## Implementation Sequence

After ADR-116 acceptance, implement in this order:

1. Completed on 2026-07-10: accept ADR-116, apply its exact amendments to
   ADR-023, ADR-030, ADR-033, ADR-034, ADR-035, ADR-038, ADR-041, ADR-044,
   ADR-063, ADR-064, ADR-080, ADR-097, and ADR-115, update the ADR register and
   roadmap boundary, and accept this exact companion revision.
2. Closed domain contracts, authority scope, binding digest, and tests.
3. Runtime profile declaration and fail-closed provider validation.
4. Dedicated binding/admission service, including exact three-party authority.
5. Restricted operation context and one-attempt bound-model controller.
6. Host-owned initialization, strict model facts, provenance, success, and
   failure transactions.
7. Restart-safe inspection tests and fault-injection crash-window tests.
8. Core full-suite verification.
9. External agentic-engine implementation and cross-repository acceptance
   against one exact Core commit.

Do not begin with plugin-side runtime mutation or copy the scratch loop into
production. Core must publish the accepted contract first.

## External Agentic-Engine Resume Gate

After Core implementation is committed, the external plugin may add a distinct
`agent.run` provider. It must:

- keep the current bounded composite `model.infer` provider unchanged;
- use a distinct provider id for `agent.run`;
- provide `agent.run` at high risk and require `model.infer`;
- declare only `agent.run.single_move.model_only.v1`;
- map the transient goal to one narrowed model request with no `model` field;
- call `context.invoke_bound_model_inference(...)` exactly once;
- return only `agent.run.provider_result.v1`;
- retain no context or callback;
- contain no Core app-service imports, operation-selected downstream provider
  or model identity, routing input, runtime mutation, tool execution, retry,
  loop, durable-id logic, direct network access, connection lookup, secret or
  environment access, filesystem I/O, subprocess execution, cross-plugin
  import, or goal/prompt/model/result logging or telemetry.

The plugin's own static plugin id and distinct `agent.run` provider id are
necessarily present in its manifest and runtime registration. The prohibition
applies to bound downstream provider/model identity and route selection inside
the handler or other executable runtime source.

Cross-repository acceptance must cover admission, denial, revocation,
provider/model override rejection, zero/one/two callback attempts, provider and
child failures, invalid results, relation failure, retained-context revocation,
missing/duplicate/malformed child facts, fresh-process lifecycle/provenance
inspection, content-free persistence, same-plugin/composite model rejection,
the complete forbidden ambient-path and content-logging source audit, and the
absence of Job/Run/Move behavior in the existing composite model adapter.

Passing plugin tests cannot accept or broaden this Core design.
