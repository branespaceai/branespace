# First System Caller Probe Plugin Design

Date: 2026-06-22

## Status

Draft for user review. Mirrors proposed ADR-026 Option B.

## Goal

Add a first repo-local first-party plugin that dogfoods runtime active caller
requirement admission while staying completely inert: no provider descriptors,
no invocation, no routing, no grants, no settings, no migrations, no HTTP
mutation, and no frontend work.

## Recommended Decision

Create a new checked-in diagnostic plugin:

```text
plugins/system.caller_probe/
```

with plugin id:

```text
ai.branespace.system.caller_probe
```

and display name:

```text
System Caller Probe
```

The plugin declares one required capability:

```text
system.provider_probe.observe
```

It provides no capabilities. Its runtime module contains a no-op
`register(context)` function so the existing runtime loader can admit it as a
runtime-loaded active caller and publish its activated required capability to
`ActiveCapabilityRegistry`.

This is the smallest useful step because ADR-025 proved a checked-in active
provider descriptor, while the checked-in active caller side is still missing.

## Architecture

The design uses the existing normal plugin lifecycle:

```text
source discovery
-> install
-> enable
-> activation preflight dependency satisfiability
-> activate
-> runtime load
-> active caller requirement publication
-> read-only runtime inspection of loaded plugin result
```

No new durable state is introduced. Active caller metadata remains
process-local runtime state inside `ActiveCapabilityRegistry`, just like active
provider descriptors. The event ledger, permission grant registry, plugin
lifecycle registry, and HTTP route set are not extended for this slice.

The kernel keeps owning active registry primitives and permission broker
behavior. `app/services/plugin_runtime` remains the only layer that imports
plugin runtime modules. `data_layer` stays persistence-only. HTTP stays
read-only and can only inspect already-mounted runtime diagnostics.

## Plugin Manifest

The plugin manifest should be:

```json
{
  "id": "ai.branespace.system.caller_probe",
  "name": "System Caller Probe",
  "version": "0.1.0",
  "type": "system",
  "entrypoints": {
    "python": "caller_probe:register"
  },
  "capabilities": {
    "provides": [],
    "requires": [
      "system.provider_probe.observe"
    ]
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {}
}
```

The requirement intentionally points at the provider probe capability. It is a
diagnostic contract dependency, not a direct dependency on provider probe
runtime implementation.

## Runtime Module

The runtime module should live at:

```text
plugins/system.caller_probe/caller_probe.py
```

It should contain only:

```python
from __future__ import annotations


def register(context):
    return None
```

The function intentionally ignores the runtime registration context. The
runtime loader itself publishes active caller requirements from the activated
manifest after the entrypoint returns successfully. The module must not import
branespace internals or another plugin.

## Runtime Behavior

When both system probes are installed, enabled, activated, and runtime-loaded,
the runtime loading result should show:

- `ai.branespace.system.provider_probe` loaded with provider id
  `ai.branespace.system.provider_probe.default`;
- `ai.branespace.system.caller_probe` loaded with no provider ids;
- exactly one active provider descriptor for
  `system.provider_probe.observe`, owned by the provider probe;
- `ActiveCapabilityRegistry.required_by("system.provider_probe.observe")`
  includes `ai.branespace.system.caller_probe`;
- `ActiveCapabilityRegistry.required_by_plugin(
  "ai.branespace.system.caller_probe"
  )` includes `system.provider_probe.observe`.

Runtime inspection over HTTP may report the caller probe in `plugin_results`
with `state: "loaded"` and `provider_ids: []`. This design does not require a
new HTTP field for active caller requirements. A later permission-decision ADR
should decide whether read-only HTTP needs that projection.

## Activation Semantics

The caller probe should remain explicitly activated only. Source catalog
presence, installation, and enablement are inert.

Activation dependency satisfiability should remain contract-based:

- activating the caller probe without any activation-valid provider candidate
  for `system.provider_probe.observe` should fail cleanly;
- activating the caller probe when the provider probe is available as an
  enabled activation-valid source candidate should succeed;
- activation should not import either probe runtime module;
- activation should not grant permissions, route capabilities, or register
  active providers or active callers.

The implementation should use existing app-service plugin commands in tests,
not direct database writes, unless a focused fixture variant is needed for a
negative runtime state.

## Error Handling

No new production error type is expected.

Existing activation preflight diagnostics should report missing required
capability when the provider probe is unavailable. Existing runtime-loading
diagnostics should cover skipped, failed import, failed entrypoint, and
missing-entrypoint variants.

The caller probe implementation should not add new error handling unless an
implementation test proves the current diagnostics cannot express the failure.

## Testing Plan

The implementation plan should use TDD and should add tests before plugin
files when practical.

Core tests:

- source discovery sees `ai.branespace.system.caller_probe`;
- source discovery alone does not import `caller_probe.py`;
- the manifest declares no provided capabilities and one required capability;
- install and enable remain inert;
- activation fails when the provider probe capability is unavailable;
- activation succeeds when the provider probe is available as an enabled
  activation-valid candidate;
- activation does not import caller runtime code;
- runtime loading after activation reports the caller probe as loaded with no
  provider ids;
- runtime loading records
  `ai.branespace.system.caller_probe` as requiring
  `system.provider_probe.observe`;
- runtime loading does not add active provider descriptors for the caller
  probe;
- source-only, enabled-but-not-activated, disabled, and missing-entrypoint
  states remain inert;
- HTTP runtime inspection remains read-only and does not add mutating routes;
- architecture guardrails still prevent `plugins/` imports and keep runtime
  import mechanics confined to `app/services/plugin_runtime`.

Focused commands should include:

```bash
.venv/bin/python -m unittest tests.test_system_caller_probe_plugin
.venv/bin/python -m unittest tests.test_system_provider_probe_plugin tests.test_plugin_runtime_loading tests.test_http_plugins
.venv/bin/python -m unittest tests.test_architecture
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

The final implementation verification should run the full test suite.

## Non-Goals

This design explicitly does not add:

- permission broker decision inspection;
- provider invocation;
- provider routing;
- permission prompts;
- automatic grants;
- durable active caller tables;
- durable active provider tables;
- runtime-loaded tables;
- runtime attempt events;
- new migrations;
- settings schemas or validators;
- secrets;
- app lifecycle hooks;
- runtime observations;
- workers;
- jobs, runs, or moves;
- projections or streams;
- plugin HTTP routes;
- mutating HTTP endpoints;
- frontend or shell work.

## Open Follow-Ups

After this caller probe exists, the next likely ADR is read-only permission
decision inspection over the existing `PermissionBroker`. That future slice can
use the system provider probe and system caller probe together to prove a real
repo-local active-provider plus active-caller decision path without invoking a
provider.
