# Capability Permission Decision Inspection Design

Date: 2026-06-22

## Status

Approved. Mirrors ADR-027 Option B.

## Goal

Add a narrow read-only diagnostic that asks whether the current local runtime
state would allow an active caller plugin to request an active capability,
without routing or invoking a provider.

The diagnostic should prove the full policy chain now made possible by
ADR-024, ADR-025, and ADR-026:

```text
source catalog
-> install / enable / activate
-> runtime load
-> active provider descriptor
-> active caller requirement
-> durable permission grants
-> PermissionBroker decision
```

## Recommendation

Implement ADR-027 Option B: a transport-neutral app-service query plus a
read-only CLI diagnostic command.

Do not add HTTP yet. Do not add provider routing or invocation. Do not mutate
permission grants. Do not change the checked-in provider probe risk class.

## Why This Is The Next Slice

The project now has:

- a durable permission grant registry and CLI grant command;
- a first checked-in active provider plugin;
- a first checked-in active caller plugin;
- a permission broker that evaluates active providers, active caller
  requirements, grants, and provider risk.

What is missing is a normal app-service/CLI path that composes those pieces and
reports the decision. This is the smallest useful bridge between inert
diagnostics and future provider execution.

## Design Summary

Add a read-only inspection query:

```python
inspect_permission_decision(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    plugin_source_roots: Iterable[Path] = (),
) -> PermissionDecisionInspectionResult
```

The query should:

1. resolve the home path without initializing it;
2. validate caller plugin id and capability name as non-empty, unpadded
   strings;
3. report missing database without creating one;
4. call existing runtime loading for activated plugins using the supplied
   source roots;
5. read durable permission grants;
6. build a `PermissionRequest`;
7. call `PermissionBroker.decide(...)`;
8. return a bounded, script-inspectable result.

The query is not a command and should not pass through command admission.
Denied permission decisions are successful inspection results, not command
failures.

## Result Shape

The app-service DTO should include:

- `app_home: Path`
- `caller_plugin_id: str`
- `capability_name: str`
- `database_error: str | None`
- `runtime_lifecycle_error: str | None`
- `runtime_activation_error: str | None`
- `runtime_failed_import_count: int`
- `runtime_failed_entrypoint_count: int`
- `runtime_failed_provider_validation_count: int`
- `source_error_count: int`
- `source_conflict_count: int`
- `decision_available: bool`
- `allowed: bool | None`
- `reason: str | None`
- `provider_status: str`
- `provider_count: int`
- `provider_id: str | None`
- `provider_plugin_id: str | None`
- `risk_class: str | None`
- `caller_active: bool`
- `caller_declares_capability: bool`

`provider_status` should be one of:

- `none`
- `unambiguous`
- `ambiguous`

If the database or runtime state is unavailable, the result should set
`decision_available` to `False`, keep `allowed` as `None`, and avoid
fabricating a broker allow/deny decision.

## CLI Shape

Add:

```bash
branespace permission-decisions inspect \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

The command should print deterministic key/value output:

```text
Branespace home: /path/to/home
Permission decision: allowed
caller_plugin_id: ai.branespace.system.caller_probe
capability: system.provider_probe.observe
reason: declared low-risk capability allowed.
provider_status: unambiguous
provider_id: ai.branespace.system.provider_probe.default
provider_plugin_id: ai.branespace.system.provider_probe
risk_class: low
caller_active: yes
caller_declares_capability: yes
```

For denied broker decisions, the command should still exit 0 and print:

```text
Permission decision: denied
reason: <broker reason>
```

Unavailable states, such as a missing database or runtime-loading diagnostic
error, should print `Permission decision: unavailable` and exit 0. Invalid
input should exit non-zero. Missing or uninitialized home must not create an
empty database.

## Runtime Behavior

The query may call the existing runtime-loading service because active
providers and active caller requirements exist only after runtime loading.

It must not:

- mount or start the plugin runtime;
- deliver `app.lifecycle.ready`;
- record runtime observations;
- call lifecycle hook handlers;
- invoke providers;
- append events;
- persist active provider or active caller state.

This keeps runtime loading process-local and diagnostic.

## Broker Behavior

The inspection should use `PermissionBroker` as the only source of truth for
allow/deny policy.

The app-service layer may compute provider/caller diagnostics for display, but
it must not duplicate or fork the broker's policy rules.

Expected broker reasons remain:

- `capability has no registered provider.`
- `capability has multiple registered providers.`
- `caller plugin is not registered.`
- `caller plugin did not declare required capability.`
- `explicit grant matched.`
- `declared low-risk capability allowed.`
- `risk class <risk> requires an explicit grant.`

## Probe Dogfood Path

The primary dogfood test should use the real repo-local source root:

```text
plugins/
```

and the real first-party plugins:

- `ai.branespace.system.provider_probe`
- `ai.branespace.system.caller_probe`

When both are installed, enabled, activated, and runtime-loaded, inspecting:

```text
caller_plugin_id = ai.branespace.system.caller_probe
capability_name = system.provider_probe.observe
```

should allow because the provider probe declares the capability as low risk.

The checked-in provider probe should remain low risk. Grant-required behavior
should be tested with temporary plugin fixtures that provide a higher-risk
capability and a matching caller fixture.

## Boundaries

ADR-027 must not add:

- HTTP endpoints;
- HTTP mutation;
- provider routing;
- provider invocation;
- provider request schemas;
- permission grant mutation;
- permission prompts;
- grant revocation, scopes, or expiration;
- durable decision tables;
- command admission for the inspection query;
- plugin runtime command APIs;
- background workers;
- jobs, runs, or moves;
- settings writes or validators;
- migrations;
- frontend work;
- new checked-in provider or caller plugins.

The query must not hand raw stores, database connections, service locators,
provider routers, permission mutators, or direct plugin implementation objects
to plugin runtime code.

## Implementation Units

Expected future implementation files:

- `branespace/app/services/permissions/decision_queries.py`
  - Owns the transport-neutral inspection query.
- `branespace/app/services/permissions/dtos.py`
  - Adds `PermissionDecisionInspectionResult`.
- `branespace/app/services/permissions/__init__.py`
  - Exports the query and DTO.
- `branespace/app/cli/main.py`
  - Adds the read-only `permission-decisions inspect` command and output
    formatting.
- `tests/test_permission_decision_inspection.py`
  - Owns app-service dogfood and fixture tests.
- `tests/test_cli.py`
  - Owns CLI behavior and output tests.
- `tests/test_architecture.py`
  - Extends guardrails only if a new bypass risk is introduced.

No production changes are expected in:

- `branespace/kernel/services/permissions/broker.py`
- `branespace/kernel/services/capabilities/registry.py`
- `branespace/data_layer`
- `branespace/surfaces/http`
- `plugins/system.provider_probe`
- `plugins/system.caller_probe`
- `shell/`

## Test Plan

The implementation plan should include tests proving:

1. Input validation rejects empty or padded caller plugin ids and capability
   names.
2. Missing home and missing database do not create a database.
3. With no active provider, the decision is denied with the broker no-provider
   reason.
4. With only provider probe active, the decision is denied because the caller
   is not registered.
5. With provider probe and caller probe active, the decision is allowed for
   `system.provider_probe.observe`.
6. The allowed decision includes the provider probe descriptor and risk class
   `low`.
7. Active caller without declared requirement is denied.
8. Multiple providers for the same capability deny as ambiguous.
9. Higher-risk fixture capability denies without grant.
10. Higher-risk fixture capability allows with matching grant.
11. Wrong-risk grant does not allow.
12. Inspection appends no events.
13. Inspection does not change plugin lifecycle state.
14. Inspection does not trigger lifecycle ready delivery or runtime
    observations.
15. CLI prints deterministic allowed output and exits 0.
16. CLI prints deterministic denied output and exits 0.
17. CLI prints deterministic unavailable output and exits 0 for missing
    database or runtime diagnostic states.
18. CLI exits non-zero for invalid input.
19. HTTP route set remains unchanged.
20. Architecture boundaries still pass.

## Open Follow-Ups

Later ADRs may design:

- provider routing before permission decisions;
- provider invocation after permission decisions;
- read-only HTTP permission decision inspection;
- user-facing permission prompts;
- grant revocation, scopes, and expiration;
- durable audit for decision attempts if external ingress requires it.

Those are deliberately out of scope for ADR-027.
