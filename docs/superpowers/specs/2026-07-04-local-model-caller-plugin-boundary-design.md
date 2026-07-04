# Local Model Caller Plugin Boundary Design

Date: 2026-07-04

## Status

Accepted. Companion to ADR-084.

## Target ADR

ADR-084: Local Model Caller Plugin Boundary

## Goal

Define the smallest first-party caller plugin needed to complete the trusted
local model-provider loop without introducing assistant, chat, or host-caller
shortcuts.

The design answers one question:

```text
What first-party caller identity should a local operator use when authorizing
and invoking one selected model provider?
```

The answer is:

```text
activated source-only caller plugin
-> manifest requires model.infer
-> exact model authority grant
-> explicit model-inference invoke caller id
```

## Current State

The repository currently has:

- accepted `model.infer` capability and request/response contracts;
- exact `model.infer.authority_scope.v1` scoped grants;
- metadata-only model invocation facts;
- first official OpenAI provider runtime;
- trusted local model invocation command;
- trusted local model authority grant/revoke commands;
- diagnostic caller probe plugins.

The repository does not yet have:

- a production-grade first-party local model caller plugin;
- a caller plugin that can be used for a real OpenAI smoke path without test
  fixtures;
- support for activated source-only caller manifests contributing active
  required-capability declarations when no runtime entrypoint exists.

## Recommended Design

Add a source-catalog plugin:

```text
plugins/core.local_model_caller/plugin.json
```

with:

```text
id: ai.branespace.core.local_model_caller
name: Local Model Caller
type: feature
entrypoints: {}
capabilities.provides: []
capabilities.requires: ["model.infer"]
```

The plugin is intentionally manifest-only in the first slice. It does not
register providers, handlers, runtime hooks, settings, migrations, brane
types, relation types, event types, projections, streams, connection types, or
UI surfaces.

Update app-service runtime loading so activated manifests contribute their
required capabilities to the active plugin registry even when they do not have
a Python runtime entrypoint.

This keeps the kernel unchanged: the kernel already models active plugin
descriptors with required capabilities. The implementation belongs in the
app-service runtime composition path.

## Alternatives Considered

### Option A: Source-Only Caller With Activated Requirements

Recommended. The caller's contract is declarative, and no fake runtime code is
needed.

### Option B: No-Op Runtime Entrypoint

Rejected. A `register()` function that does nothing would only exist to work
around current loader mechanics.

### Option C: Hidden Host Or CLI Caller

Rejected. It would violate the explicit caller rule established by ADR-082 and
ADR-083.

### Option D: First Assistant Caller

Rejected for this slice. Assistant identity belongs with conversation,
message, memory, agent, and interaction-stage semantics.

## Manifest Contract

The manifest should be closed and minimal:

```json
{
  "id": "ai.branespace.core.local_model_caller",
  "name": "Local Model Caller",
  "version": "0.1.0",
  "type": "feature",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": ["model.infer"]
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

The plugin directory should contain only `plugin.json`.

No Python file should be added for this caller in the first slice.

## Runtime Loading Refinement

Current runtime loading only contributes active plugin descriptors when a
runtime entrypoint loads. That is too narrow for declarative caller plugins.

The refined behavior should be:

```text
activated manifest
-> ActivePluginDescriptor(plugin_id, required_capabilities)
```

for all activated plugins, including source-only plugins.

Runtime-derived outputs remain restricted to plugins with runtime entrypoints:

- active provider descriptors;
- provider handlers;
- model authority descriptors;
- app lifecycle hook descriptors;
- app lifecycle hook handlers.

An activated plugin with no Python runtime entrypoint may still produce a
runtime diagnostic state such as `skipped_no_runtime_entrypoint`. That state
must not prevent its manifest-declared requirements from being visible to
permission and authority checks.

## Command Behavior

No command becomes implicit.

Users must still pass:

```text
--caller-plugin-id ai.branespace.core.local_model_caller
```

to:

```text
branespace model-inference authority grant
branespace model-inference authority revoke
branespace model-inference invoke
```

This design does not add:

- default caller selection;
- caller aliases;
- provider defaults;
- model defaults;
- model catalogs;
- automatic authority grants.

## Permission And Authority Flow

The intended flow remains:

```text
plugin lifecycle activation
-> caller declares model.infer requirement
-> provider declares model.infer provider and authority metadata
-> trusted local model authority command grants exact scoped permission
-> trusted local model invocation command invokes selected provider/model
```

Activating the local model caller does not authorize provider execution.

The scoped grant remains exact over:

```text
caller_plugin_id
capability_name
risk_class
authority_scope_schema_id
authority_scope_digest
```

## Non-Goals

This design does not add:

- assistant identity;
- chat UI;
- conversation branes;
- message branes;
- memory;
- agents;
- tools;
- prompt templates;
- prompt persistence;
- output persistence;
- autonomous behavior;
- inbox behavior;
- Web Shell controls;
- HTTP model invocation or authority mutation;
- model/provider defaults;
- automatic plugin lifecycle commands;
- provider runtime changes.

## Test Strategy

Implementation tests should cover:

- the source manifest validates and is discoverable;
- install/enable/activate works for the source-only caller;
- activated source-only caller manifests contribute `model.infer` requirement
  to active capabilities;
- source-only callers do not register providers, handlers, model authority
  descriptors, or lifecycle hooks;
- model authority grant accepts the local model caller after activation;
- model invocation with a deterministic provider succeeds after exact grant;
- model invocation remains denied before exact grant;
- no default caller is introduced;
- no runtime file exists under `plugins/core.local_model_caller/`;
- no HTTP/Web Shell model caller behavior appears.

Architecture guards should assert:

- no kernel files changed for the implementation slice;
- no data-layer migrations are added;
- no runtime entrypoint is added to the local model caller manifest;
- no Python runtime module is added in the local model caller plugin directory;
- source-only caller contribution does not create providers or handlers;
- CLI model commands still require explicit `--caller-plugin-id`;
- no assistant/chat/conversation/prompt/output persistence terms are added.

## Manual Smoke Path

After implementation, the first real OpenAI smoke path should use:

```text
ai.branespace.core.local_model_caller
```

as the explicit caller id.

The smoke path remains manual/local because it requires:

- a user-owned OpenAI API key;
- external network access;
- external data egress;
- possible provider cost;
- a selected model id.

Automated verification should remain deterministic and fake-network.

## Implementation Notes

The likely implementation touch points are:

- add `plugins/core.local_model_caller/plugin.json`;
- adjust `branespace/app/services/plugin_runtime/commands.py` so activated
  manifest requirements are represented as active plugin descriptors even when
  runtime entrypoints are absent;
- update plugin runtime tests;
- update model authority or model invocation tests to use the new caller;
- add architecture guards.

The implementation should not touch:

- `branespace/kernel/**`;
- `branespace/data_layer/**`;
- `branespace/surfaces/http/**`;
- `shell/web/**`;
- provider plugin runtime code;
- migrations.

## Next Step

After this spec is reviewed, write an implementation plan for ADR-084. The
implementation should be TDD-first and use Subagent-Driven execution.
