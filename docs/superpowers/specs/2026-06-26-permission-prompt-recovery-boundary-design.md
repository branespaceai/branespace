# Permission Prompt And Recovery Boundary Design

Date: 2026-06-26

## Context

ADR-045 introduced the first first-party high-risk permission-gated dogfood
path. A caller plugin can request a provider capability, admission can select a
high-risk provider, and the permission broker can deny before a durable grant
exists.

ADR-046 then added durable grant revocation semantics. ADR-047 through ADR-049
made permission grant audit history inspectable through trusted local reads and
the Web Shell. ADR-050 and ADR-051 made the current permission decision
visible through local HTTP and the Web Shell. ADR-052 made route-aware local
HTTP preflight diagnostics visible in the fixed Web Shell capability probe.

The system can now deny, explain, grant, revoke, audit, and inspect the first
permission-gated path through narrow local-first boundaries. It still does not
have a permission prompt or recovery model. That absence is intentional so far:
browser permission mutation requires separate user-intent, authority,
confusion-resistance, audit, and trust-presentation designs.

The next small design step is to define what a permission prompt means and when
a denied permission-gated request is safe to present as recoverable. This
boundary should prepare the system for future UI or CLI recovery flows without
adding grant/revoke controls, HTTP mutation, replay, storage, or provider
routing expansion now.

## Goals

1. Define a permission prompt as a bounded explanation of a denied or not-ready
   permission-gated request, not as a grant authority.
2. Define promptability criteria for denied permission-gated requests.
3. Define a small conceptual prompt lifecycle vocabulary:
   `not_promptable`, `promptable`, `presented`, `resolved`, `dismissed`, and
   `expired`.
4. Define required prompt facts and the data that must never be included in a
   prompt.
5. Define recovery semantics: promptability can tell a local user what would be
   needed next, but permission mutation must still go through a separately
   designed grant or revoke authority path.
6. Preserve the existing ADR-035, ADR-045, and ADR-046 split between trusted CLI
   denied traces, local HTTP non-mutating denial, and durable grant lifecycle
   audit.
7. Keep Web Shell permission management out of scope until a dedicated
   authority and user-intent design exists.

## Non-Goals

This design does not add:

- HTTP permission grant mutation;
- HTTP permission revoke mutation;
- Web Shell grant controls;
- Web Shell revoke controls;
- Web Shell prompt, approve, or recovery controls;
- new CLI commands;
- automatic prompt persistence;
- prompt expiration workers;
- automatic replay of denied requests after a grant;
- provider selectors;
- caller or capability selectors;
- source-root or plugin-source-root controls;
- provider routing expansion;
- request payload editors;
- settings or secrets behavior;
- sandboxing;
- marketplace or trust-score behavior;
- cloud sync;
- frontend permission UX;
- database migrations;
- kernel provider behavior changes; or
- changes to capability invocation, preflight, admission, grant, or revoke
  semantics.

## Options Considered

### Option A: Keep Diagnostics Without A Prompt Model

Continue with grant audit, permission decision, and preflight diagnostics only.
Denied requests remain visible as diagnostics but not as promptable recovery
subjects.

This preserves the smallest surface, but it leaves the next permission UX step
underspecified. Once the browser can show denial metadata, implementation
pressure will naturally move toward buttons, recovery hints, and prompts. Those
need explicit boundaries before they appear.

### Option B: Define Prompt And Recovery Semantics Without Mutation

Define promptability, prompt states, required facts, forbidden data, and
recovery semantics now. Do not add mutation paths, UI controls, persistence, or
replay.

This is the recommended option. It gives later ADRs a vocabulary for prompt UX
and recovery without increasing authority today. It keeps the project in the
local-first substrate phase and preserves the current sequence of small,
auditable boundaries.

### Option C: Add CLI Prompt Or Recovery Commands Now

Add CLI commands that list promptable denied requests and jump to grant or
revoke flows.

This is premature. The system has not yet defined what promptable means, which
facts are safe to retain, whether prompts are durable, or how a prompt resolves
against grant lifecycle state changes.

### Option D: Add Web Shell Prompt And Grant/Revoke UX Now

Add browser controls that explain a denial and let the user approve, grant, or
revoke directly.

This is rejected. Browser permission mutation needs a separate design for local
authority, user intent, CSRF and confusion resistance, audit, recovery, trust
presentation, and failure handling. Prompt visibility must not quietly become
permission management.

### Option E: Persist A Prompt Record For Every Denial

Automatically append durable prompt records whenever a CLI, HTTP, or Web Shell
read observes a denied permission-gated request.

This is rejected for now. Durable prompt records raise retention, spam,
deduplication, expiration, privacy, and event-ledger questions. Those questions
belong in a later persistence design if direct read projections are no longer
enough.

## Recommended Approach

Use Option B.

ADR-053 should define a permission prompt boundary without adding a permission
mutation path. A prompt is a bounded, local explanation that a permission-gated
request cannot proceed and that the request is recoverable only through a
separate explicit authority path.

The prompt model should be derived from existing permission and preflight
facts. It should not create a second permission system. Grant and revoke events
remain the durable source of truth for effective permission. Admission and
preflight continue to decide whether a request can proceed. Promptability is a
diagnostic classification over those facts.

## Prompt Subject

A prompt subject is the smallest tuple that can explain the permission problem
without replaying or exposing the original request.

Required prompt subject facts:

- source surface, such as trusted CLI, local HTTP, or Web Shell diagnostic;
- caller plugin id;
- requested capability name;
- selected provider id when route-aware preflight selected one;
- selected provider plugin id when route-aware preflight selected one;
- selected capability name when it differs from the requested capability;
- selected risk class;
- denial or not-ready reason;
- current effective grant state for the caller/capability/provider tuple;
- whether the caller is active;
- whether the caller declares the required capability; and
- diagnostic source, such as permission decision inspection, admission
  inspection, or invocation preflight.

If a fact is unavailable, the prompt model must represent that absence with a
bounded state such as `unknown` or `not_available`. It must not fill gaps with
request-controlled text or raw diagnostic payloads.

## Promptability Criteria

A denied permission-gated request is `promptable` only when all of the
following are true:

1. The caller plugin id is known and comes from activated runtime or configured
   first-party subject metadata.
2. The capability name is known and comes from a registered or declared
   capability contract.
3. The selected provider and selected risk class are known when route-aware
   admission or preflight is the diagnostic source.
4. The denial reason is one of the bounded permission, admission, or preflight
   reasons already produced by the system.
5. The effective grant state can be read or safely classified as unavailable.
6. The source surface is known.
7. The prompt can be explained without including raw request payloads, secrets,
   request headers, idempotency keys, source paths, provider payloads, or event
   JSON.
8. Presenting the prompt would not imply that the current surface has grant or
   revoke authority.

A request is `not_promptable` when any required subject fact is unknown in a way
that changes security meaning. Examples include malformed requests, unknown
callers, unknown capabilities, unresolved provider ambiguity, request-selected
source roots, request-selected provider ids outside an accepted route boundary,
runtime failures that prevent trustworthy caller/provider classification, or
diagnostics that would require exposing raw payload data to explain the denial.

Promptability must be conservative. If the system cannot explain the denial
with bounded facts, it should remain diagnostic-only rather than creating a
prompt.

## Prompt Lifecycle Vocabulary

The prompt lifecycle is conceptual in this ADR. It is not a database schema,
event type, worker contract, or browser storage model.

States:

- `not_promptable`: the system cannot safely present a recovery prompt for this
  denial.
- `promptable`: the system has enough bounded facts to present a recovery
  prompt, but no prompt has been shown by a designed surface.
- `presented`: a future approved surface has shown the prompt to the local
  user. Presentation should become auditable if prompts become durable.
- `resolved`: a future approved authority path changed the underlying
  permission condition or otherwise made the prompt no longer pending.
- `dismissed`: the local user explicitly declined or closed the prompt without
  permission mutation.
- `expired`: the prompt facts no longer match current runtime, route, provider,
  grant, caller, or capability state.

State transitions must not grant or revoke permission by themselves. Grant and
revoke remain separate durable grant lifecycle operations.

## Recovery Semantics

Promptability is not authority.

A prompt may explain that a denied request could be recovered by granting a
specific caller access to a specific high-risk capability/provider tuple. It
must not:

- grant permission;
- revoke permission;
- approve a request;
- retry or replay the denied request;
- reserve idempotency;
- create a request envelope;
- append an invocation trace;
- append a permission grant event;
- append a permission revoke event;
- append a prompt event unless a later ADR defines durable prompts;
- activate plugins;
- load provider handlers outside existing diagnostic paths; or
- mutate settings, secrets, jobs, runs, moves, branes, relations, or plugin
  lifecycle state.

Future recovery flows must route permission mutation through the grant lifecycle
boundary from ADR-046 or a later accepted authority boundary. If a grant is
created after a prompt, the user must still initiate any denied command again
through the normal invocation path. ADR-053 does not introduce automatic replay.

## Audit Expectations

The event ledger remains the source of truth for permission mutation:

- grant creates a durable grant event;
- revoke creates a durable revoke event; and
- effective permission is derived from the grant lifecycle.

Promptability calculation can remain a read-only projection over current
diagnostics. It does not need to append events in this boundary.

If a later ADR persists prompt presentation or resolution, those records should
be auditable and should reference bounded prompt subject facts rather than raw
request payloads. Durable prompt records must be deduplicated and must not
replace grant or revoke events.

This design preserves existing denial behavior:

- trusted CLI denial may remain traceable according to ADR-035;
- local HTTP denial before admission must remain non-mutating and non-tracing;
- local HTTP denial must not reserve idempotency or create request envelopes;
  and
- Web Shell read diagnostics must not append events.

## Security And Privacy Exclusions

Permission prompts must never include:

- raw request payloads;
- raw provider request or response payloads;
- raw event JSON;
- raw permission grant rows;
- request headers;
- authorization tokens;
- command authority tokens;
- shell handoff codes;
- idempotency keys;
- secret values or secret references beyond bounded identifiers accepted by a
  separate design;
- source roots or plugin source roots;
- runtime module names;
- handler function names;
- local file paths;
- tracebacks;
- stack traces;
- process environment values;
- plugin source contents; or
- database connection details.

Displayed strings must come from bounded enums or server-produced diagnostic
fields that are already allowed by accepted read boundaries. Prompt text must
not echo user-controlled payload values.

## Surface Boundaries

Trusted CLI may later gain promptability inspection or recovery commands, but
that requires a separate plan. The CLI remains the only current grant/revoke
mutation authority.

Local HTTP may later expose read-only promptability inspection, but ADR-053
does not add an endpoint. Any HTTP grant or revoke mutation remains forbidden
without a separate ADR.

The Web Shell may later display promptability as read-only diagnostics, but it
must not add grant, revoke, approve, prompt, recovery, replay, provider
selector, caller selector, capability selector, source-root, payload editor, or
browser storage controls in this boundary.

## Architecture Guard Expectations

The implementation plan for ADR-053 should include architecture guards that
continue the recent Web Shell permission boundary pattern:

1. Web Shell source must not contain grant, revoke, approve, prompt, or recovery
   controls.
2. Web Shell source must not call HTTP permission grant or revoke mutation
   routes.
3. Web Shell source must not introduce provider selectors, caller/capability
   inputs, source-root controls, payload editors, command history, replay, or
   browser storage for permission prompts.
4. Local HTTP denied capability invocation must remain non-mutating before
   admission: no idempotency reservation, request envelope, provider invocation,
   trace append, prompt event, or other event append.
5. Trusted CLI denied invocation behavior must preserve ADR-035 traceability.
6. No Python source may import from top-level `plugins/` or treat the source
   catalog as a package.

If the ADR-053 implementation is documentation-only, these guards can remain
deferred to the next implementation ADR. If any promptability helper is added,
the guards should be added with it.

## Verification Expectations

For a design-only ADR-053 step, verification is limited to spec review and git
cleanliness.

If ADR-053 later adds an accepted ADR document, tests, or promptability code,
the implementation should run at least:

```sh
.venv/bin/python -m unittest tests.test_architecture
.venv/bin/python -m unittest tests.test_capability_admission_inspection
.venv/bin/python -m unittest tests.test_http_capability_invocation_preflights
.venv/bin/python -m unittest tests.test_local_http_capability_invocations
.venv/bin/python -m unittest tests.test_cli
```

Before merge, broader verification should include:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

## Consequences

Positive consequences:

- The project gains a vocabulary for permission prompts before any prompt UI or
  mutation path exists.
- Future grant/revoke UX has a bounded recovery model to build on.
- The current Web Shell read-only boundary remains intact.
- Promptability stays diagnostic and conservative.
- Existing grant lifecycle audit remains the durable source of truth for
  permission changes.

Tradeoffs:

- The design adds another conceptual state model before there is a visible
  prompt surface.
- A later implementation still needs to decide whether prompt presentation is
  ephemeral, projected, or durable.
- Recovery remains manual until a separate authority design adds explicit
  commands or UI.

## Acceptance Criteria

1. ADR-053 defines permission prompt semantics without adding grant/revoke
   mutation.
2. Promptability is conservative and based on bounded permission, admission, or
   preflight facts.
3. Prompt lifecycle states are named and explicitly non-authoritative.
4. Recovery requires a separate explicit grant/revoke authority path.
5. Prompt facts exclude raw payloads, secrets, headers, idempotency keys,
   source roots, provider payloads, event JSON, tracebacks, and plugin internals.
6. Existing trusted CLI denied trace behavior remains preserved.
7. Existing local HTTP denied-before-admission behavior remains non-mutating and
   non-tracing.
8. Web Shell grant/revoke/prompt/approve/recovery controls remain out of scope.
9. No provider routing, frontend permission UX, database migration, background
   worker, sandboxing, marketplace, cloud sync, or settings/secrets behavior is
   added.

## Follow-Up Work

Likely follow-up ADRs:

- an accepted ADR-053 document that records this prompt and recovery boundary;
- a small promptability read projection if direct permission/preflight
  diagnostics become insufficient;
- CLI-only prompt recovery commands after promptability is implemented;
- Web Shell read-only prompt display after a dedicated presentation design;
- Web Shell grant/revoke UX only after dedicated authority, user-intent,
  confusion-resistance, audit, and trust-presentation designs;
- durable prompt presentation/resolution events only after retention,
  deduplication, expiration, and privacy are designed; and
- generic permission inspector UX only after fixed dogfood paths have proven the
  model.
