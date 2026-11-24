# ADR-040: Local HTTP Command Authority, Idempotency, And Recovery

Date: 2026-06-24

## Status

Accepted

Amended with ADR-116/153/159 on 2026-11-23. The authenticated Shell presents
new recipients of app-derived chat history and records the operator's decision
for that conversation before disclosure. A sandboxed view cannot consent.

Amended by ADR-176 on 2026-10-13 for dedicated local registry acquisition,
bootstrap-trust and install commands. Admission precedes parsing, home access
and egress; registry websites gain no local command authority.

Amended by ADR-175 on 2026-10-05 only for closed native-authenticated pre-Core
storage commands. Their separate setup authority and bounded bootstrap intent
custody require no Core database; they neither accept the ordinary local bearer
nor widen ordinary command admission, capability authority or idempotency rules.
Authentication still precedes body parsing and private-state access. The existing
handoff exchange remains an in-memory exchange, not a setup mutation.

Amended by ADR-173 on 2026-10-05 for stable person identity separate from the non-identifying local HTTP bearer and browser binding.


Amended by ADR-174 on 2026-10-05 for distinct managed human, enrolled-node and prior-attempt evidence authority; local bearer/idempotency rules do not authenticate remote teammates or executors.

Amended in place on 2026-07-14 to admit the dedicated direct-operator
`agent.run` HTTP command without widening generic capability invocation.

Amended by ADR-121 on 2026-07-17 to exclude embedding and Memory operations
from generic HTTP invocation and admit only dedicated host-owned settings,
Memory-aware agent, and revectorization commands.

Clarified by ADR-121 on 2026-07-18: HTTP Memory revectorization start and
cancel use separate caller-supplied bounded keys; CLI revectorization remains
outside this HTTP registry, and its Job metadata request digest is not a retry
key.

Amended by ADR-122 on 2026-07-22 to exclude critical computer execution from
generic HTTP invocation and require its dedicated supervised or Run-delegated
authority in addition to HTTP command authority.

Clarified on 2026-07-22 by ADR-122's normative companion: the first HTTP
computer profile is direct-supervised only, has no HTTP approval route, and
requires out-of-band `local.cli` controlling-terminal approval before the
idempotent execute command.

Amended by ADR-123 on 2026-07-26 to admit dedicated challenge preparation,
host-owned controlling-terminal and trusted Web Shell approval ceremonies,
start, in-Run computer-operation approval, cancellation, and metadata-only
inspection for `agent.run.sequential.trusted_host.v1`, with separate bounded
HTTP idempotency namespaces. The HTTP bearer remains origin authority only;
neither it nor raw `approved`, `confirmed`, or equivalent fields can supply
human consent. ADR-122's direct-supervised no-HTTP-approval profile remains
unchanged.

Amended by ADR-125 on 2026-08-15 only for explicitly selected v2 constructed
starts of `agent.run.sequential.trusted_host.v1`. Their fresh reservation stays
`in_progress` through Run, construction, and gate; one authority-serialized
terminal CAS to `completed` is the durable HTTP release claim, and strict
readback precedes one handoff. Preterminal CAS/readback uncertainty remains
`in_progress`; post-readback delivery loss leaves `completed`; duplicates are
metadata-only. No X0/Xi, disclosure bytes, or response-derived commitments or
hashes persist. Generic HTTP invocation rejects the exact construction-only
`agent.run.sequential.response.transform` capability before routing or provider
work; every other generic capability, namespace, and unselected v1 remain
unchanged. The HTTP bearer remains origin authority, never consent.

Amended in place on 2026-08-20 to admit the four existing plugin lifecycle
commands through authority-verified `local.http` without adding runtime reload,
remote package acquisition, or a generic plugin command dispatcher.

Amended by ADR-129 on 2026-08-20 to admit dedicated durable plugin-registry
source management and explicit bounded metadata egress through
authority-verified `local.http`, without admitting remote package acquisition
or arbitrary URL fetching.

Amended in place on 2026-08-21 to admit exact inspect, grant, and revoke
operations for the leaf-model authority of one prepared direct-Agent-Run
profile, without admitting generic HTTP permission mutation or model
invocation.

Amended by ADR-138 on 2026-08-24 to make that dedicated authority projection
profile-aware for exactly two conversation-history profiles. Their unchanged
leaf-model grant and distinct history-egress grant remain separately
inspectable and conjunctive; no generic HTTP permission surface is admitted.

Amended by ADR-132 on 2026-08-21 to admit one bounded idempotent local artifact
import command after authority verification, without admitting Agent Run
attachments, computer-resource materialization, or model content egress.

Amended by ADR-133 on 2026-08-21 to let the existing authority-verified
onboarding prepare and apply commands request one closed, host-owned,
process-local runtime expansion. No generic runtime route, plugin-selected
load, replacement, unload, or restart command is admitted.

Amended by ADR-134 on 2026-08-22 to admit one authority-verified, idempotent
durable conversation-turn submission command and bounded private session
inspection. The browser remains a disposable projection and the bearer remains
origin authority, not Agent Run or model authority.

Amended by ADR-141 on 2026-08-25 only to reject the construction-only
`construction.transform` capability from generic HTTP invocation before
routing, provider work, or trace construction. No generic construction HTTP
command, source adapter, sink, or bearer-derived construction authority is
admitted.

Amended by ADR-149 on 2026-08-29 to exclude `memory.items.query` and
`memory.item.forget` from generic HTTP invocation and admit only their
dedicated authority-verified, bounded, no-store Memory-manager operations.

Amended by ADR-162 on 2026-09-05. A one-time ADR-042 trusted launch remains
the initial browser bootstrap path, while proof from an active
installation-scoped browser-profile binding is the one narrow additional path
that may reacquire the current process-local command bearer without presenting
an old bearer. The bearer remains memory-only, process-local, shared,
non-identifying, and unavailable to plugins. Binding revocation immediately
denies binding-derived presenters and trust-management operations but cannot
retroactively terminate ordinary requests already admitted solely by the
shared bearer.

Amended by ADR-164 on 2026-09-05. After one exact plugin lifecycle command has
durably succeeded and reports that process reconciliation is required, only a
supervised installed Core, or fixed-origin development Core under ADR-164's
2026-09-25 amendment, may arm one host-owned post-response generation
rollover. This is not a caller-selectable restart command, generic runtime
control, lifecycle retry, or activation rollback; an unsupervised development
Core continues to require an honestly reported manual restart.

Amended by ADR-159 on 2026-09-06: dedicated tools/source/catalog/Profile commands and exact tool-operation approval gain bounded idempotency and live CLI/Web presenter proofs; HTTP bearer authority and raw Booleans never supply argument consent.
Its 2026-09-08 presenter-key clarification returns only public Job-session metadata; deriving the tool-signing key requires the existing private parent presenter key.

Amended by ADR-160 on 2026-09-06: typed OAuth commands use separate metadata-discovery and browser-ceremony approvals, option snapshots, authenticated phase-specific presenter proofs and bounded idempotency; neither phase nor HTTP bearer substitutes for the other.

Clarified 2026-09-25: onboarding prepare/apply lifecycle mutations share the
agent-activity admission fence. A refusal precedes lifecycle effects and grants
no retry, runtime replacement, or provider authority.

Amended by ADR-164 on 2026-10-04: admit only the fixed, explicitly confirmed
`shell.runtime.restart` host command, authenticated before payload processing,
fenced to the exact Core generation, and coalesced by the supervised host latch.
No caller-selected process control or provider action is admitted. Its response
finalizer requests existing graceful settlement; the Shell never replays the
command after an ambiguous response. See ADR-164 for runtime-lifetime recovery.

## Context

Loopback reachability, CORS, browser origin headers, cookies, and a page served
by the local shell are not authority to mutate the local node or invoke plugin
providers. HTTP retries and concurrent requests also require duplicate
suppression at the side-effect boundary, but that operational state must not
become an unbounded command ledger.

The local HTTP surface therefore needs a common command-authentication
boundary, command-specific admission under ADR-023, an authenticated readiness
view, and narrow idempotency or recovery rules for the operations that need
them.

## Decision

Every HTTP operation that mutates local-node or domain state must be explicitly
command-admitted. The in-memory shell bootstrap in ADR-042 is not such a
command and cannot mutate local-node state. The shared HTTP authority proves
only that a request may reach command admission; each application command
still owns its payload, capability, permission, idempotency, and durable-fact
rules.

### Plugin lifecycle admission during agent activity

Amended in place on 2026-09-24: one Core generation serializes admission of
its authenticated plugin install, enable, disable and activate commands with
agent submissions and direct Run starts. A lifecycle command is refused before
any lifecycle effect while an agent operation is admitted, a conversation turn
is queued/running/cancelling, or a direct Run is executing in this Core. Admission
and the complete lifecycle command share one host-owned gate; a Shell-only
busy check is insufficient. Cancellation intent alone does not release activity.
Historic Run rows, including interrupted nonterminal Runs whose workers are
gone, are not new activity and are neither rewritten nor replayed by this rule.
Startup turn reconciliation retains unknown outcomes. An unreadable pending-turn
projection fails closed.

The HTTP refusal is a definite pre-effect 422 response with the bounded code
`plugin.agent_activity`, translated by the Shell to a fixed explanatory message.
The Shell retains the normal plugin dialog, presents its standard alert,
and releases its exact reconciliation hold; it neither retries the command nor
requests rollover. The operator can explicitly retry after activity settles.
This conservative rule covers every plugin, including unrelated installations.
It does not introduce hot reload or a cross-process lock: concurrent out-of-band
CLI lifecycle administration of a running Core remains outside this host gate.
ADR-164's rollover and exact runtime/permission checks remain necessary after
an admitted change.

### Host-Owned Command Authority

The local server composition root generates or receives a high-entropy bearer
token and binds it to a non-empty local authority scope. Verification uses
constant-time comparison and returns only an allowed decision, bounded reason,
and authority scope.

The sole accepted presentation is exactly one
`Authorization: Bearer <token>` header. The scheme is case-sensitive and the
value permits no alternate header, cookie, query, body, duplicated-header, or
whitespace-normalized form.

The token:

- is host-owned and process-local;
- is not user identity, a browser session, a permission grant, a capability
  handle, or a provider binding;
- is not supplied or generated by plugins or providers;
- is not accepted from command payloads, query parameters, ordinary settings,
  cookies alone, or manifest data;
- is not persisted in SQLite, events, traces, logs, status, or inspection
  results; and
- does not bypass command admission, provider routing, permission, exact
  capability authority, or payload validation.

For an authority-bearing local-node command, missing, malformed, or invalid
authority rejects before command admission, home or database access, runtime
loading, grant reads, provider routing, provider execution, idempotency
reservation, lifecycle mutation, or event append. Bounded header and request
syntax may be decoded only as needed to reach that rejection safely.

The trusted HTTP adapter supplies `local.http`; clients cannot choose command
origin. ADR-042 governs how a trusted local shell receives the process-local
token.

### Authenticated Invocation Preflight

The HTTP surface retains two distinct diagnostics:

- an unauthenticated read-only view of the `local.cli` invocation subject;
  and
- an authority-verified read-only view of the actual `local.http` subject.

The latter verifies command authority before reading caller, capability, or
provider selectors deeply or touching local state. It then reuses ADR-028
command, routing, permission, and handler readiness.

Preflight accepts no payload, idempotency key, command origin, runtime control,
grant mutation, or trace control. It invokes no provider, reserves no
idempotency row, appends no event, and initializes no missing database.
`ready` remains a snapshot, not proof that a later command will execute.

### Generic HTTP Capability Invocation

The admitted generic HTTP capability command follows this order:

```text
host authority
-> bounded header and request validation
-> capability-specific exclusions
-> command admission for local.http
-> JSON-object payload validation
-> route, permission, and handler readiness
-> atomic idempotency reservation
-> selected provider invocation
-> metadata-only invocation trace
-> idempotency finalization
```

The command accepts only caller plugin id, capability name, optional requested
provider id, and a JSON-object payload. Command origin, selected provider
metadata, risk, permission state, runtime controls, source roots, invocation
id, and trace controls are host-owned.

The generic HTTP command excludes:

- `model.infer`, whose dedicated authority and egress boundary is governed by
  ADR-079;
- `model.embed`, whose distinct vector-space authority is governed by ADR-121;
- `agent.run`, whose dedicated durable commands and profiles are governed by
  ADR-116; and
- `memory.observe`, `memory.recall`, and `memory.revectorize`, whose private
  content, binding, disclosure, and lifecycle rules are governed by ADR-121;
  and `memory.items.query` and `memory.item.forget`, whose private inventory,
  logical-forget, revision, and provider-database rules are governed by
  ADR-149;
  and
- `computer.execute`, whose exact resource binding, critical authority,
  one-attempt effect, cancellation, and provenance are governed by ADR-122.

After authority and bounded syntax identify any excluded capability, the
request is denied before home or database access, runtime loading, grant
reads, handler lookup, idempotency reservation, event append, or lifecycle
mutation. This generic route creates no model, embedding, agent, Memory, or
settings-action HTTP surface. Dedicated typed commands below do not change
that exclusion.

### Direct-Operator Agent Run

`POST /api/v1/agent-runs` is a dedicated typed command for the bounded ADR-116
profile. Its request contains an explicit agent provider id, model provider
id, model id, and `agent.run.request.v1` payload. It contains no caller plugin
id, command origin, selected-provider facts, risk, grant, runtime control, or
plugin-authored route.

After bearer verification, trusted HTTP composition supplies `local.http` and
attributes the attempt to the fixed local-node operator surface principal. The
principal is not a plugin id or authenticated human identity. The admitted
typed request is authority for this attempt only; it creates no permission
grant, reusable handle, background delegation, or authority for plugin code.
ADR-116 still requires the selected agent provider plugin's exact bound-model
authority before any lifecycle or provider effect.

The supported public direct app-service operation admits `local.cli` only.
`local.http` is accepted only by the private host-composition path reached
after the verifier above; an internal caller cannot obtain HTTP authority by
supplying that origin string to the CLI operation.

`local.http` remains the provenance origin for the bound child model call. The
generic HTTP invocation endpoint and its public preflight still reject direct
`model.infer`; that surface prohibition must not reject a child call already
admitted inside this typed agent operation.

The command order is:

```text
host HTTP authority
-> bounded transport validation
-> agent command admission
-> exact request and explicit binding validation
-> exact agent-provider model authority
-> durable idempotency reservation
-> durable agent lifecycle and provider execution
-> idempotency finalization
```

One server generation uses the same sealed mounted runtime snapshot for this
agent command's request admission, exact binding, handler lookup, child-model
preparation, and all execution-time revalidation. Editing plugin source cannot
replace a handler in a running generation. The synchronous provider operation
crosses an explicit worker-thread boundary so it cannot block the HTTP event
loop.

The idempotency scope has no caller plugin. It includes command name,
`local.http`, local authority scope, `agent.run`, selected agent provider, and
the idempotency key; the request digest also covers the model provider, model
id, and validated agent payload. Duplicate attempts never reinvoke either
provider. As with generic invocation, completed response content is not stored
for replay; duplicates receive bounded operation metadata only.

If Core reports `outcome_unknown`, or the host catches an unexpected failure
after reservation without proof of the durable outcome, the registry remains
`in_progress`. It is not guessed to be `failed` or `completed`. Same-key
duplicates remain suppressed as `duplicate_in_progress` until the bounded
record expires, while durable agent inspection remains the authority for any
facts that may have committed.

This endpoint is not an arbitrary plugin endpoint dispatcher. Future shell
ergonomics may expose one client facade or a host-owned catalog of typed
surface operations, but the backend must retain contract-specific admission
and may not accept a bare plugin id plus opaque payload as authority.

### Exact Direct-Agent Model Authority

The trusted Shell may inspect, grant, or revoke the exact authority set of a
prepared direct-Agent-Run profile through `GET`, `PUT`, or
`DELETE /api/v1/agent-runs/model-authority`. The original request shape still
derives only the one `model.infer.authority_scope.v1` grant of the legacy
model-only profile. An explicit ADR-138 history profile additionally derives
`agent.run.conversation_history_egress_authority_scope.v1`; every other
profile is rejected. This remains a dedicated application operation for the
ADR-116 direct-operator path, not a generic HTTP grant surface.

The request identifies the exact agent provider, its expected owning plugin,
the exact leaf model provider, its expected owning plugin, and the model. Core
prepares the same sealed-runtime binding used by Agent Run admission, rejects
ownership drift, and derives the caller, capability, risk, provider class,
egress class, connection type, authority scope, digest, command origin, and
event actor. The client cannot author or lower any of those facts. Bearer
verification precedes query or body parsing and all runtime or grant reads.

Inspection reports the leaf and history records separately and their
conjunction. Grant and revoke require an explicit user action. A history grant
atomically activates both required records, treating an active leaf as an
idempotent no-op; a history revoke changes only the history record, while the
existing leaf revoke remains separate. Neither onboarding, preset selection,
page load, inspection, nor Run submission grants authority. No grant submits
or replays a Run. Core derives the exact profile, binding, disclosure class,
selection-contract digest, and both grant keys; the client supplies no scope,
risk, classification, or digest. Mutations delegate to the ordinary durable
scoped-permission lifecycle and return `no-store` projections without
secrets, goals, history, or model content.

These convergent exact mutations accept no idempotency key and create no HTTP
command-idempotency record. If delivery or commit outcome is uncertain, the
Shell performs one read-only inspection to reconcile current state; it does
not repeat the mutation or submit a Run. Generic permission grant and revoke
remain trusted CLI-only operations, and generic HTTP `model.infer` remains
prohibited.

### Dedicated Plugin Registry Source Commands And Egress Reads

ADR-129 admits one separate application-service family for durable local
plugin-registry source authority. Authenticated local HTTP may create, fully
replace the mutable document of, delete, list, and inspect an exact source. It
may also explicitly probe or browse one exact enabled source through the
host-owned bounded registry protocol agent.

Bearer verification occurs before body parsing, source-state access, durable
mutation, or network contact. Network-causing reads require the same authority
even though they do not mutate local state. Requests name an exact current
source identity; they cannot supply a fetch URL, redirect, proxy, credential,
transport downgrade, remote bearer, plugin lifecycle identity, or fallback
source. Responses are typed, bounded, and `no-store`.

This is not a generic HTTP client, plugin command dispatcher, or marketplace
installer. The browser receives neither Core's bearer nor an arbitrary fetch
primitive, and registry metadata never enters the plugin lifecycle commands
below. ADR-129 governs source identity, explicit egress, offline behavior, and
the remote-acquisition gate.

### Dedicated Plugin Lifecycle Commands

Authenticated local HTTP may reach exactly these existing application
commands:

```text
kernel.plugins.install
kernel.plugins.enable
kernel.plugins.disable
kernel.plugins.uninstall
kernel.plugins.activate
```

The trusted adapter supplies `local.http` and the fixed local-node operator
initiator. Each request names one exact plugin id and echoes the bounded source
and lifecycle identity projected by the current plugin catalog. The
application command re-resolves that identity and rejects stale, missing,
ambiguous, conflicting, or source-drifted input before the requested lifecycle
transition. Request data cannot select source roots, manifest paths outside
the configured catalog, command origin, actor, runtime loaders, migration
paths, artifact stages, or activation outcomes.

These commands retain ADR-008 and ADR-012 phase meaning. Install does not
enable; enable does not activate; activate does not import code into the
already mounted process; disable does not erase history or claim that already
running same-user code was contained. The 2026-11-22 ADR-008 amendment admits
explicit uninstall for the exact installed identity, including when its source
is absent. Successful removal has no remaining lifecycle state. Runtime load, unload, reload, caller- or
plugin-selected process restart, marketplace acquisition, URLs, arbitrary
filesystem paths, and a generic settings-action dispatcher remain unavailable
through this family. ADR-164 adds only a host-selected result: after durable
success explicitly requires reconciliation, a supervised installed Core may
arm one post-response whole-generation rollover through its private one-shot
requester.

These local lifecycle transitions are state-reconcilable and already
idempotent for the same exact current identity, so they do not enter the
bounded HTTP command-idempotency registry. A Shell does not automatically
retry after transport ambiguity. It refetches authoritative lifecycle,
activation, and runtime projections and presents an unresolved outcome when
those projections cannot prove the resulting phase. Activation may stage
artifacts and run separately governed plugin migrations; a disconnected
client never treats cancellation as rollback.

Under ADR-164, the initiating page's managed reconciliation controller locks
every protected stable command facade during the planned process transition and
verifies the exact activation-matched runtime projection after authority
recovery. That browser lock is not backend revocation. A sibling non-lifecycle
request admitted before Core begins shutdown stays bound to the immutable old
mounted generation and settles under its existing contract. Response loss does
not suppress the already-armed rollover, and neither response loss nor failed
replacement startup repeats or rolls back the lifecycle mutation.

Every response and error is bounded and `no-store`. Bearer verification occurs
before request-body parsing, source discovery, home access, lifecycle
mutation, migration work, artifact staging, or event append. The bearer is
origin authority only: it does not establish plugin trust, grant a capability,
approve egress, or make same-user plugin execution contained.

### Dedicated Computer Execution

Authenticated HTTP may reach a dedicated typed computer-execution application
service governed by ADR-122. The bearer proves only the `local.http` origin and
local authority scope. It is not critical-operation consent, a resource
binding, or a Run delegation. Execution additionally requires one exact
single-consumption supervised authorization or one atomically reserved
allowance from an exact finite Run-bound delegation.

The HTTP adapter cannot accept provider, risk, trust, isolation, authority,
environment, secret, limit, presenter, confirmation, or cancellation-policy
overrides in the semantic request. The first profile exposes authenticated
resource inspection, challenge preparation, execute, and metadata-only
operation inspection. It has no HTTP approval route and rejects raw
`confirmed`, `approved`, or equivalent fields.
The exact transient plan must first be displayed and approved by ADR-122's
`local.cli` controlling-terminal presenter.

Only HTTP execute requires `Idempotency-Key`. Challenge preparation does not,
and CLI creates no registry row. Duplicate suppression is scoped to exact
origin, authority scope, challenge, binding, request schema, and token-keyed
plan commitment. The binding digest transitively commits the exact provider,
so duplicate classification needs no separate provider field or runtime mount;
it never stores or hashes the raw request outside that commitment. An uncertain
dispatch or terminal readback remains
in-progress or otherwise non-replayable, and durable physical-resource
quarantine—not registry retention—prevents a new key or alias from causing a
second provider effect. Duplicate responses are metadata-only.

ADR-122's sole normative companion fixes the direct-supervised operation,
one-shot challenge, expiry, approval, presenter, idempotency, quarantine, and
terminal schemas and transitions. Run-bound delegation remains gated and is
not admitted through these routes.

### ADR-121 Plugin Settings And Memory Operations

Authenticated HTTP may expose `kernel.plugin_settings.replace`, the
`agent.run.single_move.memory_aware.v1` form of
`kernel.agent_runs.invoke`, `kernel.memory_revectorizations.start`, and
`kernel.memory_revectorizations.cancel`. Read-only provider options, settings,
settings actions, Jobs, and
action status remain queries, not provider invocation or action authority.
There is no public raw `memory.observe` or `memory.recall` endpoint in this
profile.

`kernel.plugin_settings.replace` requires an exact active plugin/schema and an
expected settings revision, recursively rejects raw secrets, validates one
complete closed document, and commits the event/projection transactionally.
A retry against the consumed revision conflicts without invoking a provider;
the settings body is not added to the idempotency registry. Saving a model
target grants no selection, connection, secret, invocation, or egress
authority.

The Memory-aware agent command uses an opaque caller-supplied non-content
idempotency key that host code never derives from a goal. It uses no body
digest. The first admitted attempt consumes the key in its command,
authority-scope, and profile namespace. While its bounded record is retained,
reuse never reinvokes a provider; after expiry, a new admitted attempt may
execute. Changed non-content selectors may conflict, while content is neither
persisted, hashed, nor compared. This is an exception to the model-only digest
rule above.

A `settings_actions` item referencing `memory.revectorize.v1` maps only to
`kernel.memory_revectorizations.start`; it is not itself a command or grant.
Start seals the exact Memory provider, corpus, generations, settings revision,
embedding binding, idempotency, and corpus-wide egress decision before it
creates a Job. It also records a revocable Job-specific authorization so the
operation-specific runner may reconcile that exact work after restart. The
host authors and atomically persists it with Job/start reservation; generic Job
metadata cannot supply it. Startup requires one exact matching nonterminal Job
and authorization. Missing, duplicate, mismatched, cancelled, or terminal
evidence denies acquisition before another effect. Cancel follows ADR-121's
cutover fence: a committed private promotion is reconciled as completion, not
cancelled. The bearer is never stored.

Revectorization uses the bounded registry only over non-content command and
selection metadata. Duplicate or conflicting requests cannot redispatch the
same Job. Every Memory-aware HTTP response uses `Cache-Control: no-store`;
errors are sanitized, and durable/status data contain no prompt, Memory text,
vector, score, item identity, provider body, or content digest. No generic plugin-action
endpoint, plugin-chosen route, opaque payload dispatcher, or reusable
background authority is admitted.

HTTP start and cancel consume caller-supplied keys in their separate command
namespaces. The local CLI consumes no key and creates no registry row. A
deterministic non-content digest in revectorization Job metadata seals the
admitted command and binding; it is not an idempotency key.

ADR-149 additionally admits dedicated authenticated Memory-item query and
logical-forget operations. Query accepts only bounded paging and local search
selectors and exposes one exact active provider's validated private projection.
Forget accepts one exact item, scope, expected revision, and bounded action id;
the provider's private transactional action record owns idempotency. Neither
operation enters the generic HTTP capability or command-idempotency path, and
Core persists no Memory content, private item identity, cursor, vector, score,
or search text. An uncertain write is reconciled by bounded readback rather
than automatic retry.

### Bounded Idempotency Registry

Generic HTTP capability invocation requires a validated idempotency key. The
key is caller-supplied request metadata, not authority or a secret, and
secret-shaped keys are rejected.

The SQLite registry is operational duplicate-suppression state, not canonical
truth. It atomically reserves immediately before the protected provider call.
Its scope includes:

- command name and `local.http` origin;
- authority scope;
- caller plugin id;
- capability name;
- requested provider id when present; and
- idempotency key.

A deterministic SHA-256 digest over canonical validated scope and payload
distinguishes the same request from a conflicting reuse. The registry records
only bounded state and references: `in_progress`, `completed`, or
`failed`; selected provider and invocation ids; optional trace reference;
bounded failure codes; and timestamps.

Reservation outcomes are `reserved`, `duplicate_in_progress`,
`duplicate_completed`, `duplicate_failed`, or `conflict`. Only
`reserved` may invoke the provider. Same scope, key, and digest suppresses a
second call; the same scope and key with another digest conflicts.

Rows never store raw payload, provider response data, bearer tokens, secrets,
permission grants, callables, module names, tracebacks, locals, or source
paths. The first successful attempt may return validated response data to its
caller, but duplicates receive bounded metadata only; response replay is not
promised.

Records expire. The current default retention is 24 hours, with opportunistic
cleanup on registry access. No worker or scheduler is created. The registry
applies only to commands that explicitly require it; it does not record
queries, CLI commands, lifecycle hooks, streams, token chunks, telemetry, or
every event.

Trace failure and idempotency finalization must never reinvoke a provider.
Meaningful completed work remains represented by its domain facts and the
metadata-only invocation trace governed by ADR-034.

### Fixed Permission Recovery

Local HTTP admits one non-generic permission recovery command:

```text
kernel.permission_recovery.recover_system_gate
```

It is hard-bound to:

```text
caller:     ai.branespace.system.permission_gate_probe_caller
capability: system.permission_gate_probe.observe
provider:   no caller-selected provider
risk:       high
subject:    local.http invocation preflight
```

The request cannot select a subject, provider, risk, actor, prompt, source,
payload, command origin, or grant state. After host authority and command
admission, recovery may mutate only when the immediately recomputed
promptability result is complete and trustworthy: the fixed caller and
capability match, selected provider facts are known, the high-risk permission
is denied, the effective grant is absent or revoked, and source, runtime,
database, and grant diagnostics contain no uncertainty.

Recovery delegates to the existing durable permission-grant lifecycle. It
does not create a second state machine, direct SQL path, generic HTTP grant
command, prompt ledger, recovery ledger, provider invocation, denied-request
replay, or capability trace. Existing permission domain events remain the
durable facts.

This fixed recovery is naturally duplicate-safe through promptability and the
grant lifecycle, so it creates no command-idempotency row and accepts no
idempotency key. The generic permission grant and revoke commands remain
trusted CLI operations under ADR-010.

## Scope And Package Boundary

This ADR governs the common local HTTP authority and the capability-invocation,
direct agent-run, and fixed-recovery rules above. Other command-specific HTTP
operations, such as connection and secret management under ADR-074, must
explicitly reuse the authority boundary and define their own admission and
idempotency semantics.
No route becomes mutating merely because the verifier exists.

HTTP adapters verify authority, validate transport schemas, call one
transport-neutral application command, and encode bounded results. They do
not import SQL stores, runtime loaders, provider handlers, event stores,
permission stores, concrete plugins, or command-policy internals. SQL,
reservation atomicity, retention, and pruning remain in the data layer.

## Consequences

Local HTTP mutation is possible without equating loopback access with
authority. Command authentication, origin admission, capability permission,
provider execution, idempotency, and permission recovery remain separate.
The operational registry suppresses duplicate external side effects without
persisting sensitive content or competing with the event ledger.
