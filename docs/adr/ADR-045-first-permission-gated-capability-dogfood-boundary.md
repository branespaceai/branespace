# ADR-045: First Permission-Gated Capability Dogfood Boundary

Date: 2026-06-25

## Status

Accepted

## Context

ADR-024 added a CLI-only permission grant command. ADR-027 added permission
decision inspection. ADR-029 made capability admission route-aware and
permission-aware. ADR-030 through ADR-034 then built preflight and first local
provider invocation. ADR-039 through ADR-044 added the local HTTP command
boundary, local HTTP authority, bounded idempotency, Web Shell fixed probe
dogfood, and authenticated local HTTP preflight.

The checked-in system provider probe currently dogfoods the low-risk path:

```text
ai.branespace.system.caller_probe
-> system.provider_probe.observe
-> ai.branespace.system.provider_probe.default
```

That path is valuable and should remain low-risk. It powers the first Web Shell
diagnostic invocation and proves that a browser-origin command can invoke one
fixed system probe when command authority exists.

What is still missing is a repo-local first-party dogfood path for a capability
that must be denied until an explicit durable permission grant exists. Tests
already use temporary high-risk fixtures, but those fixtures do not prove that
the real repo-local plugin catalog, lifecycle, runtime loading, preflight,
grant command, local invocation, local HTTP invocation, idempotency, and trace
inspection all agree on the same first-party system plugin contracts.

The next slice should prove that path without turning the Web Shell into a
permission console, without adding HTTP grant mutation, and without confusing
the existing low-risk provider probe.

## Definitions

A **permission-gated capability dogfood path** is a checked-in first-party
plugin path whose selected provider declares a non-low risk class and therefore
requires an explicit durable permission grant before capability admission can
succeed.

A **permission gate probe** is a harmless diagnostic provider used only to
exercise the permission gate. Its risk class is intentionally `high` so the
broker requires a grant, but the handler itself must remain deterministic,
local, side-effect-free, and non-secret-bearing.

A **permission gate probe caller** is a separate first-party plugin that
declares the permission gate capability as a required capability. It exists so
the permission grant key exercises the normal caller/capability/risk tuple
instead of an artificial in-process shortcut.

The first dogfood grant key is:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
risk_class: high
```

## Options Considered

### Option A: Keep Using Temporary High-Risk Test Fixtures

Continue proving grant-required behavior only through test-created temporary
plugins.

This is the lowest product impact and keeps the repo-local catalog small. It
also misses the main dogfood point: first-party plugins should use the same
source discovery, lifecycle, activation, runtime, preflight, admission, grant,
invocation, and trace path that external plugins will use.

### Option B: Add Separate Repo-Local Permission Gate Probe Plugins

Add two checked-in first-party system plugins:

```text
plugins/system.permission_gate_probe/
plugins/system.permission_gate_probe_caller/
```

The provider plugin declares and registers:

```text
system.permission_gate_probe.observe
risk_class: high
provider_id: ai.branespace.system.permission_gate_probe.default
```

The caller plugin declares:

```text
requires: system.permission_gate_probe.observe
```

Both plugins remain inert until explicitly installed, enabled, and activated
through the existing CLI lifecycle. The only grant mutation remains the
existing CLI permission grant command.

This proves the missing permission-gated chain while preserving the low-risk
Web Shell probe and avoiding new frontend, HTTP grant, or provider-routing
scope.

### Option C: Change The Existing Provider Probe To High Risk

Change `system.provider_probe.observe` from `low` to `high` and use the
existing provider/caller probe pair.

This is rejected. The existing probe intentionally represents the smallest
low-risk capability invocation dogfood path. Raising its risk class would
break the semantics of ADR-043 and ADR-044, force the Web Shell diagnostic
path to require permission grant setup, and blur two separate responsibilities:
low-risk command invocation and grant-required admission.

### Option D: Add A Web Shell Permission Grant UX Now

Add browser UI for granting permission to the high-risk probe, then invoke it
from the shell.

This is rejected for now. A browser permission grant UX is a sensitive command
surface. It needs its own design for authority, user intent, scope, revocation,
expiration, audit, provider trust display, and anti-confusion controls. The
first permission-gated dogfood path should use the already accepted CLI grant
command.

## Decision

Use Option B.

Add a separate repo-local provider/caller pair for permission-gated dogfood.
The plugins are first-party system plugins, but they are not bootstrapped,
auto-installed, auto-enabled, or auto-activated.

Provider plugin:

```text
directory: plugins/system.permission_gate_probe/
plugin_id: ai.branespace.system.permission_gate_probe
name: System Permission Gate Probe
entrypoint: permission_gate_probe:register
capability: system.permission_gate_probe.observe
risk_class: high
provider_id: ai.branespace.system.permission_gate_probe.default
```

Caller plugin:

```text
directory: plugins/system.permission_gate_probe_caller/
plugin_id: ai.branespace.system.permission_gate_probe_caller
name: System Permission Gate Probe Caller
entrypoint: permission_gate_probe_caller:register
requires: system.permission_gate_probe.observe
```

The provider handler returns a bounded JSON object such as:

```json
{
  "probe": "system.permission_gate_probe",
  "permission_gate": "granted"
}
```

The provider handler must not read settings, read secrets, perform network
I/O, write files, mutate SQLite directly, append events directly, invoke other
providers, start workers, or depend on the Web Shell.

## Expected Behavior

Before the grant exists, normal lifecycle and runtime loading may succeed, but
admission must deny the selected high-risk provider:

```text
preflight_state: admission_denied
admission_state: denied
permission_allowed: no
selected_risk_class: high
reason: risk class high requires an explicit grant.
```

Before the grant exists, CLI and local HTTP invocation must not call the
provider handler. Trusted CLI invocation still uses the existing ADR-035
metadata-only trace path for denied local invocation attempts when the event
ledger exists, preserving local auditability. Local HTTP invocation must reject
before idempotency reservation, provider invocation, trace append, or event
append.

The grant is created only through the existing CLI command:

```sh
python -m branespace permission-grants grant \
  --home "$HOME/.branespace-dev" \
  --caller-plugin-id ai.branespace.system.permission_gate_probe_caller \
  --capability-name system.permission_gate_probe.observe \
  --risk-class high
```

After the grant exists, preflight and admission must become ready/admitted for
the selected high-risk provider, and CLI/local HTTP invocation may succeed.
Successful invocation must record the normal capability invocation trace with:

```text
selected_provider_id: ai.branespace.system.permission_gate_probe.default
selected_provider_plugin_id: ai.branespace.system.permission_gate_probe
selected_capability_name: system.permission_gate_probe.observe
selected_risk_class: high
```

Repeated grant commands for the same caller/capability/risk tuple remain
idempotent and must not append duplicate grant events.

## Operational Preconditions

Manual local dogfood remains explicit. A developer prepares the home out of
band:

```sh
python -m branespace plugins install ai.branespace.system.permission_gate_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
python -m branespace plugins enable ai.branespace.system.permission_gate_probe \
  --home "$HOME/.branespace-dev"
python -m branespace plugins activate ai.branespace.system.permission_gate_probe \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins

python -m branespace plugins install ai.branespace.system.permission_gate_probe_caller \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
python -m branespace plugins enable ai.branespace.system.permission_gate_probe_caller \
  --home "$HOME/.branespace-dev"
python -m branespace plugins activate ai.branespace.system.permission_gate_probe_caller \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins
```

The denied state is expected until:

```sh
python -m branespace permission-grants grant \
  --home "$HOME/.branespace-dev" \
  --caller-plugin-id ai.branespace.system.permission_gate_probe_caller \
  --capability-name system.permission_gate_probe.observe \
  --risk-class high
```

## Boundary Rules

The implementation must preserve these boundaries:

1. Top-level `plugins/` remains a source catalog and must not become a Python
   package.
2. Branespace package code must not import `plugins` or `plugins.*`.
3. Plugin source discovery continues to read `plugin.json` files as data only.
4. Runtime imports remain confined to the existing plugin runtime loading path.
5. The new runtime modules may only be imported for currently activated
   plugins with Python entrypoints.
6. Activation preflight remains inert and does not import runtime modules.
7. No HTTP route grants permission.
8. No Web Shell control grants permission or invokes the high-risk probe.
9. No provider routing policy changes are introduced.
10. No provider selection preference, priority, fan-out, fallback, or
    marketplace trust logic is introduced.
11. No settings validators, migrations, background workers, HTTP endpoints,
    secrets, external services, or real provider integrations are introduced.

## Required Tests

Implementation must prove the smallest complete chain:

1. Source discovery sees the new plugin manifests without importing runtime
   modules.
2. Install, enable, and activate work through the existing lifecycle commands.
3. Activated contract inspection reports the provider capability as `high` and
   the caller requirement correctly.
4. Runtime loading imports only activated runtime modules and registers one
   provider handler for the permission gate probe.
5. Admission/preflight deny before the grant and report `selected_risk_class:
   high`.
6. CLI invocation before grant reports `admission_denied` and records the
   existing ADR-035 metadata-only denied trace with `selected_risk_class: high`.
7. Local HTTP invocation before grant reports `admission_denied`, does not
   reserve idempotency, and does not record a trace.
8. CLI permission grant creates exactly one durable grant and one grant event.
9. Repeating the same grant is idempotent and creates no duplicate event.
10. Admission/preflight become ready after the grant.
11. CLI invocation after grant succeeds and records a trace with
    `selected_risk_class: high`.
12. Local HTTP invocation after grant succeeds, completes idempotency, and
    records a `local.http` trace with `selected_risk_class: high`.
13. Existing low-risk provider/caller probe tests continue to pass unchanged.
14. Architecture guards confirm no package import, source discovery import,
    activation import, HTTP grant route, Web Shell grant control, or direct
    top-level plugin import was added.

## Verification

The implementation should run focused tests first:

```sh
.venv/bin/python -m unittest \
  tests.test_system_permission_gate_probe_plugin \
  tests.test_capability_admission_inspection \
  tests.test_capability_invocation_preflight \
  tests.test_http_capability_invocation_preflights \
  tests.test_capability_invocations \
  tests.test_local_http_capability_invocations \
  tests.test_http_capability_invocations \
  tests.test_cli \
  tests.test_architecture
```

Before merge, run:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

Manual smoke testing should install, enable, and activate both permission gate
plugins, confirm preflight/invocation denial before the grant, grant the tuple
through CLI, confirm readiness after the grant, invoke through CLI, invoke
through local HTTP with an authority token and idempotency key, and inspect
events/traces for `selected_risk_class: high`.

## Non-Goals

This ADR does not add:

- HTTP permission grant mutation;
- Web Shell permission grant UI;
- Web Shell high-risk invocation controls;
- generic capability invocation UI;
- provider priority, preference, routing policy, fan-out, or fallback;
- provider marketplace trust metadata;
- permission revocation;
- permission expiration;
- grant scopes beyond the existing caller/capability/risk tuple;
- settings validators;
- secrets;
- plugin migrations;
- background workers;
- streaming;
- model providers;
- real external provider plugins;
- sandboxing;
- durable jobs/runs/moves for invocation;
- response persistence or replay;
- frontend plugin surfaces;
- changes to the existing low-risk `system.provider_probe.observe` contract.

## Consequences

The repo gains the first checked-in first-party plugin path that is expected to
fail until a permission grant exists. This increases confidence that the
permission broker is not merely unit-tested, but actually exercised through the
same plugin lifecycle and invocation pipeline that future external plugins
will use.

The cost is one more diagnostic plugin pair in the repo-local catalog. Keeping
the names explicitly diagnostic and keeping activation explicit prevents those
plugins from becoming accidental product features.
