# ADR-133: Bounded Onboarding Runtime Generation Expansion

Date: 2026-08-21

## Status

Accepted

Accepted on 2026-08-21 after the owner required first-run provider discovery
and Agentic readiness without a manual Core restart.

Amends: ADR-016, ADR-040, ADR-118

Builds on ADR-008, ADR-012, ADR-042, ADR-081, ADR-130, and ADR-131.

Amended by ADR-140 on 2026-08-26 to add the exact first-party local lexical
spatial-semantics provider as the fourth closed onboarding runtime. Its
registration-only, stateless, local, no-network contribution fits the existing
candidate constraints; every other eligibility and generation rule is unchanged.

## Context

Activation is durable administrative admission, while runtime loading is a
separate process-local phase. That separation is intentional. It prevents a
lifecycle command, source query, or browser refresh from importing executable
plugin code.

It also leaves a first-run gap. The onboarding application service must install,
enable, activate, and configure the selected provider before ADR-131 can ask
that provider for account-visible models. Under the original single-snapshot
server rule, the provider becomes usable only after an operator restarts Core,
opens a newly handed-off Shell URL, and repeats the selection. That is not an
acceptable installation experience for either a local Ollama provider or a
cloud provider.

The architecture admission gate is met. CLI and authenticated local HTTP/Web
are concrete consumers of the same onboarding application service; process
generation ownership and executable import authority change; a manual restart,
a self-restarting server, and a generic hot-reload endpoint have materially
different continuity and trust consequences; ADR-016 explicitly reserved a
later accepted generation rollover; and the eligible plugins and contribution
families are closed and already implemented.

## Decision

Branespace admits one host-owned, **monotonic onboarding runtime expansion**.
It is an internal phase of the existing onboarding provider-prepare and apply
commands. It is not a plugin lifecycle command and exposes no generic runtime
load, reload, unload, or restart operation.

The operation may add only these first-party onboarding runtimes:

```text
ai.branespace.core.agentic_engine
ai.branespace.provider.openai
ai.branespace.provider.ollama
ai.branespace.spatial.local_lexical
```

The eligible set is host code, not request data, registry metadata, manifest
metadata, or a configurable setting. Adding another runtime requires a later
architecture amendment and focused conformance evidence.

### Exact Candidate Construction

After ordinary install, enable, activation, and connection reconciliation, the
application service may construct one candidate from the mounted host's exact
Branespace home and configured source roots. It uses the normal ADR-016 and
ADR-118 runtime loader. A caller cannot supply a path, module, entrypoint,
artifact revision, plugin identifier outside the closed set, or alternate
loader.

Candidate construction must prove all of the following before publication:

- every requested runtime is enabled, successfully activated, and loaded from
  its exact activation-matched manifest and staged artifact revision;
- source discovery, activation, import, entrypoint, provider-contract, and
  contribution validation report no failure for a requested runtime;
- every runtime already present in the mounted generation remains present with
  the same activated manifest digest and runtime artifact revision;
- no plugin is replaced, disabled, removed, or downgraded;
- both the existing and candidate loaded-plugin sets are subsets of the closed
  onboarding set; and
- the candidate contributes no app lifecycle hook, computer-resource resolver,
  mounted computer resource, or other facet whose admission requires a new
  mount, startup delivery, cleanup owner, or host generation.

The accepted registration-only contribution families include capability
providers and handlers, provider contract sidecars, model inference and
embedding authorities, static and account-backed model catalogs, exact Agent
Run model requirements, and the Agentic Engine's sealed sequential-worker
launch recipe. Candidate construction does not invoke any provider, discover
models, transmit data, start a worker, deliver `app.lifecycle.ready`, or grant
model authority.

### Atomic Monotonic Publication

The candidate is complete and immutable before publication. The mounted runtime
publishes it with one process-local generation-pointer change. Failure before
that change leaves the current mounted generation untouched. There is no
partial registration and no durable `runtime_loaded` truth.

An operation that already captured the prior immutable snapshot may complete
against it. New operations capture the newly published snapshot. The expansion
does not revoke prior operation scopes, unload Python modules, stop resources,
or claim that Python code is contained. The old callable objects remain valid
until ordinary in-flight references disappear.

Repeating the operation for the same exact activated identities is idempotent.
Changing an already loaded runtime's artifact, removing a runtime, introducing
a prohibited facet, or expanding a non-onboarding plugin is outside this
boundary and continues to require a separately admitted replacement generation
or process restart.

### Application And Surface Semantics

The transport-neutral onboarding application service owns expansion. CLI and
authenticated local HTTP/Web call the same prepare/apply operations and receive
the same bounded result. The trusted Shell bearer proves command origin only;
it does not grant provider invocation, model use, data egress, or permission
approval.

Provider preparation follows this order:

```text
install and enable exact provider
-> activate exact staged artifact
-> reconcile its connection and secret references
-> validate and publish bounded runtime expansion
-> query the exact active provider's model catalog
```

Final apply expands the Agentic Engine, the local lexical spatial-semantics
runtime, and both selected provider runtimes before compiling defaults that
depend on them. Runtime inspection, onboarding readiness, model catalog
operations, and Agentic surfaces capture the currently published mounted
snapshot rather than a server-construction copy.

If bounded expansion cannot be proven, the command returns a fixed,
secret-free failure and preserves completed durable lifecycle steps. It does
not silently claim readiness or automatically retry an uncertain external
operation. A restart remains an explicit recovery path for cases outside this
decision, but it is not part of the supported first-run flow.

### Ollama Boundary

ADR-081 remains unchanged. Onboarding may suggest and explicitly probe the
local Ollama endpoint and list models already exposed by that daemon. It does
not install Ollama, start or supervise its daemon, pull or delete models, or
turn a failed probe into a runtime-expansion failure. Those are separate
external-effect and lifecycle decisions.

## Alternatives Rejected

### Require A Manual Restart During Onboarding

This breaks the browser authority handoff, loses form continuity, and asks a
first-time user to understand an internal activation/runtime distinction before
they can choose a model.

### Let Core Restart Itself

A self-restart needs a supervisor, command-drain and recovery semantics, bearer
and presenter-session handoff, failure recovery, and platform-specific process
ownership. None is admitted by the current local server contract.

### Add A Generic Runtime Reload Endpoint

Arbitrary reload would need replacement, unload, lifecycle replay, resource
cleanup, in-flight operation, plugin-surface, and hostile-code semantics. It is
far broader than the closed first-run need.

### Import A Provider Lazily During Model Discovery

Lazy import collapses routing with lifecycle admission and makes a read depend
on hidden executable loading. It would violate ADR-016's explicit phase
boundary.

## Consequences

A blank local node can prepare OpenAI or Ollama, discover available models, and
finish the Agentic defaults plus the first local spatial-neighborhood provider
in one Shell session. Activation remains inert; only the host-owned onboarding
command can request the separately validated process-local expansion. The cost
is one narrow generation mechanism and dynamic snapshot capture in application
endpoints. Generic hot reload, runtime replacement, plugin unload, Ollama
management, alternate spatial providers, and arbitrary plugin expansion remain
deliberately unavailable.
