# First System Provider Probe Plugin Design

Date: 2026-06-22

## Status

Draft for review. Mirrors ADR-025 Option B.

## Goal

Add a first repo-local first-party plugin that dogfoods runtime active provider
descriptor admission while staying completely inert: no invocation, no routing,
no grants, no settings, no migrations, no HTTP mutation, and no frontend work.

## Recommended Decision

Create a new checked-in diagnostic plugin:

```text
plugins/system.provider_probe/
```

with plugin id:

```text
ai.branespace.system.provider_probe
```

and display name:

```text
System Provider Probe
```

The plugin declares one low-risk provided capability:

```text
system.provider_probe.observe
```

The runtime module registers one matching active provider descriptor:

```text
ai.branespace.system.provider_probe.default
```

This is the smallest useful step because the underlying runtime/provider
admission mechanics already exist, but a checked-in first-party provider plugin
does not.

## Architecture

The design uses the existing normal plugin lifecycle:

```text
source discovery
-> install
-> enable
-> activate
-> runtime load
-> active provider descriptor validation
-> process-local ActiveCapabilityRegistry publication
-> read-only runtime inspection
```

No new durable state is introduced. Active provider descriptors remain
process-local runtime facts. The event ledger, permission grant registry, and
plugin lifecycle registry are not extended for this slice.

The kernel keeps owning descriptor validation and registry primitives.
`app/services/plugin_runtime` remains the only layer that imports plugin
runtime modules. `data_layer` stays persistence-only. HTTP stays read-only and
can only inspect the runtime projection that already exists.

## Plugin Manifest

The plugin manifest should be:

```json
{
  "id": "ai.branespace.system.provider_probe",
  "name": "System Provider Probe",
  "version": "0.1.0",
  "type": "system",
  "entrypoints": {
    "python": "provider_probe:register"
  },
  "capabilities": {
    "provides": [
      {
        "name": "system.provider_probe.observe",
        "risk_class": "low"
      }
    ],
    "requires": []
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

The capability name is intentionally diagnostic. It should not be reused as a
real product capability later unless a future ADR gives it operational meaning.

## Runtime Module

The runtime module should live at:

```text
plugins/system.provider_probe/provider_probe.py
```

It should contain only:

```python
from __future__ import annotations


def register(context):
    context.provide_capability(
        provider_id="ai.branespace.system.provider_probe.default",
        capability_name="system.provider_probe.observe",
        risk_class="low",
    )
```

The runtime module should not import branespace internals. It receives its only
authority from the registration context.

## Runtime Inspection

After the plugin is installed, enabled, activated, and runtime-loaded,
`/api/v1/plugins/runtime` and the corresponding app-service inspection should
report:

- one loaded plugin result for `ai.branespace.system.provider_probe`;
- provider ids containing `ai.branespace.system.provider_probe.default`;
- one active provider descriptor with:
  - `provider_id`: `ai.branespace.system.provider_probe.default`
  - `provider_plugin_id`: `ai.branespace.system.provider_probe`
  - `capability_name`: `system.provider_probe.observe`
  - `risk_class`: `low`

The endpoint remains a read-only inspection surface. It must not invoke the
provider or mutate permission grants.

## Error Handling

Runtime provider validation failures should continue to use existing
`failed_provider_validation` diagnostics. In particular:

- provider capability not declared in the activated manifest fails validation;
- provider risk class mismatch fails validation;
- duplicate provider ids fail validation;
- provider id equal to a plugin id fails validation;
- no partial active provider descriptor remains when validation fails.

The provider probe implementation should not add new error types unless an
implementation test proves the current diagnostics cannot express the failure.

## Testing Plan

The implementation plan should use TDD and should add tests before plugin
files when practical.

Core tests:

- source discovery sees `ai.branespace.system.provider_probe`;
- source discovery alone does not import the runtime module;
- install and enable remain inert;
- activation remains inert with respect to runtime imports and active providers;
- runtime loading after activation reports the provider probe as loaded;
- runtime inspection lists exactly the expected active provider descriptor;
- disabled or unactivated states register no provider;
- a fixture with mismatched manifest/runtime capability fails provider
  validation and leaves no active provider;
- HTTP runtime inspection remains read-only and does not add mutating routes;
- architecture guardrails still prevent `plugins/` imports and keep runtime
  import mechanics confined to `app/services/plugin_runtime`.

Focused commands should include:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading tests.test_http_plugins tests.test_system_provider_probe_plugin
.venv/bin/python -m unittest tests.test_architecture
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

The final implementation verification should run the full test suite.

## Non-Goals

This design explicitly does not add:

- provider invocation;
- provider routing;
- permission broker decision inspection;
- automatic grants;
- permission prompts;
- durable provider tables or events;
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

After this provider probe exists, the next likely ADR is permission-decision
inspection over a selected active provider descriptor. That future slice should
still avoid provider invocation and should decide whether it belongs in CLI
only, read-only HTTP, or both.
