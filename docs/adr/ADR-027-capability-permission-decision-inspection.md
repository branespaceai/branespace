# ADR-027: Capability Permission Decision Inspection

Date: 2026-06-22

## Status

Accepted

## Context

ADR-024 made durable permission grants dogfoodable through a CLI-origin command.
ADR-025 added the first checked-in system plugin that runtime-registers an
active provider descriptor. ADR-026 added the first checked-in system plugin
that declares a required capability and becomes an active caller after normal
runtime loading.

The permission broker already has the kernel-level policy logic for answering
whether a caller plugin may request a capability from the current active
capability registry. That policy combines:

- active provider descriptors;
- active caller plugin descriptors and declared requirements;
- durable permission grants;
- provider-declared effective risk class.

However, there is still no normal app-service or CLI diagnostic that composes
the real first-party probes, runtime loading, durable grants, and the
`PermissionBroker` into one inspectable decision. The only ways to exercise
that full shape are direct unit tests or hand-built registry fixtures.

The next slice should make the policy decision inspectable without making the
capability callable. The question is:

```text
Would this active caller currently be allowed to request this active capability?
```

That question must remain separate from:

- provider routing;
- provider invocation;
- command admission for mutations;
- permission grant creation;
- prompt or approval UX;
- jobs, runs, moves, or durable work scheduling;
- HTTP mutation.

## Options Considered

### Option A: Keep Permission Decisions Kernel-Only

Continue testing permission decisions only through direct `PermissionBroker`
unit tests and runtime-loading fixtures.

This keeps the app surface smaller, but it leaves the first real provider and
caller probes disconnected from the broker path. After ADR-025 and ADR-026,
the system has enough substrate to inspect the decision without invoking
anything.

### Option B: Add Read-Only App-Service And CLI Decision Inspection

Add a transport-neutral read-only app-service query that:

1. resolves the local home without initializing it;
2. loads the current activated plugin runtime diagnostics without starting app
   lifecycle hooks;
3. reads durable permission grants;
4. constructs a `PermissionRequest`;
5. asks `PermissionBroker` for a deterministic decision;
6. returns an inspection DTO with the decision and bounded diagnostics.

Expose the query through a CLI diagnostic command. The CLI supplies no command
origin because this is not a mutation and does not pass through command
admission.

This proves the next policy boundary while preserving ADR-011's separation
between dependency satisfiability, routing, grants, and invocation.

### Option C: Add A Read-Only HTTP Permission Decision Endpoint

Expose the same inspection through HTTP now.

This is technically read-only, but it expands the browser-facing API before the
CLI/app-service diagnostic shape is proven. Permission decision inspection will
likely become useful over HTTP later, but early HTTP exposure risks turning a
diagnostic into an API contract before routing, identity, and invocation are
designed.

### Option D: Add Provider Routing Or Invocation

Use the provider probe and caller probe to make a real capability request.

This is too early. Routing and invocation require provider selection, request
schemas, permission decision placement, execution failure semantics, audit
events, and durable jobs/runs/moves. Those must be designed after the
read-only policy decision boundary is inspectable.

## Decision

Use Option B.

Add a read-only capability permission decision inspection query and a CLI
diagnostic command. The first slice inspects decisions only; it does not route
or invoke providers.

The inspection input is:

- caller plugin id;
- capability name;
- local home;
- plugin source roots used to load activated runtime diagnostics.

The app-service query composes existing subsystems:

```text
home + source roots
-> runtime loading diagnostics
-> ActiveCapabilityRegistry
-> durable permission grants
-> PermissionBroker.decide(PermissionRequest)
-> inspection result
```

Runtime loading is diagnostic and process-local. The inspection must not call
mounted runtime `start()`, deliver `app.lifecycle.ready`, or record runtime
observations.

## CLI Shape

Add a read-only CLI group:

```bash
branespace permission-decisions inspect \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

The command prints a script-inspectable diagnostic result. A denied permission
decision is a successful inspection and should exit 0. An unavailable decision,
such as a missing database or runtime-loading diagnostic error, should also be
reported as an inspection result and should exit 0. Invalid input should exit
non-zero. Missing or uninitialized home must not create a database.

The output should include:

- Branespace home;
- caller plugin id;
- capability name;
- decision state: `allowed`, `denied`, or `unavailable`;
- broker reason;
- provider status: `none`, `unambiguous`, or `ambiguous`;
- provider id, provider plugin id, and risk class when exactly one active
  provider descriptor exists;
- caller active status;
- whether the active caller declares the requested capability;
- bounded runtime diagnostic counts or errors needed to explain unavailable
  decisions.

The CLI must not create grants, activate plugins, enable plugins, start
runtime lifecycle, invoke providers, append events, or open HTTP mutation.

## Decision Semantics

The first decision path should use the existing `PermissionBroker` exactly for
policy. It should not duplicate broker rules in the application service.

Expected broker outcomes remain:

- no active provider for the capability denies;
- multiple active providers for the capability denies as ambiguity;
- unknown active caller denies;
- caller that did not declare the required capability denies;
- matching durable grant allows;
- low-risk declared capability allows without an explicit grant;
- medium, high, critical, and physical risk classes require an explicit grant.

The inspection layer may add explanatory provider and caller diagnostics, but
the allow/deny result and reason come from the broker.

The checked-in provider probe declares `system.provider_probe.observe` as
`low`, so the real provider+caller probe path should allow without a durable
grant once both plugins are activated and runtime-loaded.

Grant-required behavior should be proven with temporary test plugin fixtures
that declare a higher-risk provider descriptor. The checked-in provider probe
should not be changed to a higher risk class merely to exercise grants.

## Relationship To Runtime Loading

Decision inspection depends on active capability descriptors, so it may call
the existing runtime-loading service for activated plugins. This is the same
diagnostic import boundary used by runtime inspection.

The inspection must preserve these constraints:

- source discovery, install, enable, activation preflight, and activation
  remain separate from runtime loading;
- runtime loading imports only activated plugin runtime modules with Python
  entrypoints;
- runtime loading validates provider descriptors against activated
  declarations;
- runtime loading publishes active caller requirements from activated
  manifests;
- runtime loading remains process-local and does not persist active providers,
  active callers, or decision results;
- app lifecycle delivery is not triggered.

Runtime loading failures should make the decision unavailable with clear
diagnostics, not cause partial mutation or a fabricated broker denial.

## Relationship To Permission Grants

The inspection reads durable permission grants as local policy state. It does
not create, update, revoke, or validate grants against source, lifecycle,
activation, runtime, or provider selection state.

The existing CLI grant command from ADR-024 remains the only grant mutation
path in this slice. Grant creation continues to be admitted through
`local.cli`; decision inspection is a query and has no command origin.

## Relationship To Routing And Invocation

Decision inspection is not provider routing.

The first slice should use `PermissionBroker`'s current unambiguous-provider
rules. If multiple active providers exist for a capability, the decision is
denied as ambiguous. This preserves ADR-011: provider ambiguity is not an
activation error, but it is also not silently resolved by permission policy.

Future provider routing may later select a concrete provider before permission
evaluation. That later design must stay explicit and must not treat this
inspection command as an invocation API.

Decision inspection is not provider invocation. It must not call any provider
function, runtime object, route handler, network API, shell command, model API,
or plugin-owned implementation.

## Relationship To HTTP

This ADR does not add HTTP routes.

HTTP remains read-only and unchanged. A future ADR may add an HTTP read-only
permission decision endpoint after the CLI/app-service result shape is proven.
Mutating HTTP remains out of scope until a separate HTTP command policy ADR
designs local authority, browser origin policy, CSRF, idempotency, and response
semantics.

## Boundaries

This ADR does not add:

- provider routing;
- provider invocation;
- provider request schemas;
- capability execution APIs;
- generic command dispatch;
- plugin runtime command APIs;
- permission grant creation, revocation, prompts, scopes, or expiration;
- durable decision tables;
- generic decision event appenders;
- HTTP endpoints;
- HTTP mutation;
- settings writes or validators;
- migrations;
- frontend or shell UI work;
- background workers;
- jobs, runs, or moves;
- new checked-in provider or caller plugins;
- changes to the checked-in provider probe risk class.

The inspection must not pass raw stores, database connections, service
locators, provider routers, or direct plugin implementation objects into plugin
runtime code.

## Testing Requirements

The implementation should prove:

1. The app-service query validates caller plugin id and capability name as
   non-empty, unpadded strings.
2. Missing or uninitialized home does not create a database.
3. With no active provider, inspection returns a denied decision with the
   broker reason for no registered provider.
4. With the provider probe activated but the caller probe inactive, inspection
   denies because the caller plugin is not registered.
5. With both provider and caller probes activated and runtime-loaded,
   inspection allows `ai.branespace.system.caller_probe` to request
   `system.provider_probe.observe` with the low-risk broker reason.
6. The allowed probe decision includes the unambiguous provider descriptor:
   `ai.branespace.system.provider_probe.default`, provider plugin id
   `ai.branespace.system.provider_probe`, and risk class `low`.
7. A caller that is active but did not declare the capability is denied.
8. Multiple active providers for the same capability deny as ambiguous.
9. A higher-risk temporary fixture capability denies without a matching durable
   grant.
10. The same higher-risk fixture allows after a matching durable grant exists.
11. A grant with the wrong risk class does not allow the request.
12. Decision inspection does not append events.
13. Decision inspection does not activate, enable, install, or disable plugins.
14. Decision inspection does not trigger app lifecycle ready delivery or
   runtime observations.
15. The CLI inspection command prints allowed and denied results
   deterministically and exits 0 for both broker outcomes.
16. The CLI inspection command prints unavailable results deterministically and
   exits 0 for expected missing database or runtime diagnostic states.
17. The CLI inspection command exits non-zero for invalid input.
18. HTTP remains unchanged and has no mutating route decorators.
19. Architecture tests continue to prevent direct imports from top-level
   `plugins/`, HTTP command bypasses, and runtime imports outside the app
   runtime-loading boundary.

## Consequences

branespace gains the first user-visible diagnostic for the real capability
permission policy path.

The system can now prove this chain without executing a provider:

```text
source discovery
-> install / enable / activate
-> runtime load
-> active provider descriptor
-> active caller requirement
-> durable grants
-> PermissionBroker decision
-> read-only CLI diagnostic
```

This creates a stable inspection seam for later provider routing and
invocation work while keeping all action-taking behavior out of scope.
