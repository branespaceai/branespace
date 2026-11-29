# ADR-133: Bounded Onboarding Runtime Generation Expansion

Date: 2026-08-21

## Status

Accepted

Owner-approved in-place amendment, 2026-11-30, coordinated across ADR-081, ADR-133 and ADR-146.
The six exact providers added to the registration-only delta below may be
requested from configured sources through the ordinary admission path.

In-place amended with ADR-081/146 on 2026-10-26 at the owner's request: add the
exact vLLM local provider to the registration-only onboarding set. Its loopback
connection and optional authentication retain ordinary provider authority.

In-place amended with ADR-146 on 2026-10-26 at the owner's request: the closed
onboarding set now includes the exact first-party context compaction runtime
alongside the Agentic Engine, so new instances receive both foundations.
ADR-095/097/138 retain compaction ownership, Profile consent and model egress;
installation and runtime publication grant no compaction authority.

In-place amended with ADR-081/146 on 2026-10-25 with owner approval: add the
four exact cloud runtimes below and replace the unconditional Ollama management
exclusion with a separately invoked, explicitly reviewed provider-owned setup
capability. Registration and expansion themselves still perform no such effect.

Accepted on 2026-08-21 after the owner required first-run provider discovery
and Agentic readiness without a manual Core restart.

Amends: ADR-016, ADR-040, ADR-118

Builds on ADR-008, ADR-012, ADR-042, ADR-081, ADR-130, and ADR-131.

Amended by ADR-140 on 2026-08-26 to add the exact first-party local lexical
spatial-semantics provider as the fourth closed onboarding runtime. Its
registration-only, stateless, local, no-network contribution fits the existing
candidate constraints; every other eligibility and generation rule is unchanged.

Amended by ADR-146 on 2026-08-27 to admit one separately validated,
resource-bearing standard-foundation expansion for the exact local Memory and
local macOS computer runtimes. ADR-133's registration-only path remains
unchanged for every earlier eligible runtime.

Amended by ADR-146 on 2026-09-30: its resource-bearing exception selects exactly
one local computer plugin from Core's closed macOS, Windows, or Linux host
mapping. Both mounted and ephemeral pre-import sets exclude other OS computer
additions. An unknown OS or missing exact source blocks setup without fallback;
the mapping grants no native readiness, conformance, permission, or effect.

Amended with ADR-146 on 2026-09-30 with owner approval to add only the exact
Gemini and Anthropic inference runtimes to the registration-only addition set.
Their ordinary text-model and account-catalog contributions retain every exact
activation, pre-import, monotonicity, connection and authority check. This adds
no model list, function-tool compatibility, native-tool claim, or effect grant.

In-place amended on 2026-08-29 after independent Agent-tool provider testing
exposed that whole-generation closure incorrectly rejected an unrelated
registration-only plugin that Core had already mounted before onboarding. The
closed set now governs only additions to a mounted generation. A candidate may
retain an outside-set runtime only with the exact activated identity and exact
normalized non-callable contribution projection already mounted; it may not
add, replace, remove, remount, or replay that plugin. Ephemeral onboarding
runtime construction remains wholly within the closed set.

In-place amended on 2026-09-10 with ADR-140's corresponding amendment: the
local vector relevance runtime replaces the lexical runtime in the closed
onboarding set. Its registration declares the existing relevance query,
planner, and worker facets; database access and model egress remain separately
authorized by ADR-156/161. Setup activates the inert Core Conversations message
source without requiring a Python runtime, and seeds the vector provider's
settings from the user's selected embedding target. Existing settings are
preserved. These steps do not grant query, maintenance, or model authority.

Clarified 2026-09-25 with ADR-040: authenticated onboarding prepare/apply
commands share the lifecycle agent-activity admission fence. A required release
replacement is rejected before onboarding writes and reviewed through the
exact plugin lifecycle command and ADR-164 reconciliation before setup continues;
onboarding cannot silently replace an already-mounted release or weaken
monotonic expansion.

Amended by ADR-172 on 2026-10-04 for plugin-owned calendar calculation,
canonical scheduled occurrence admission and its explicit, finite deferred
local presentation authority. Only ADR-172's named scheduling boundary changes;
ordinary execution, browser authority and per-effect permissions remain exact.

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

The operation may add only these first-party onboarding runtimes
(including `ai.branespace.scheduler.local`, added by ADR-172):

```text
ai.branespace.core.agentic_engine
ai.branespace.context.compaction
ai.branespace.provider.openai
ai.branespace.provider.ollama
ai.branespace.provider.vllm
ai.branespace.provider.gemini
ai.branespace.provider.anthropic
ai.branespace.provider.bedrock
ai.branespace.provider.azure
ai.branespace.provider.vertex
ai.branespace.provider.cloudflare
ai.branespace.provider.deepseek
ai.branespace.provider.groq
ai.branespace.provider.lmstudio
ai.branespace.provider.mistral
ai.branespace.provider.openrouter
ai.branespace.provider.xai
ai.branespace.relevance.local_vector
ai.branespace.scheduler.local
```

The eligible set is host code, not request data, registry metadata, manifest
metadata, or a configurable setting. Adding another runtime requires a later
architecture amendment and focused conformance evidence.

For a mounted expansion, this set is the exact **delta boundary**, not a claim
that the host's entire pre-existing runtime generation contains only onboarding
plugins. A separately activated plugin that the process already mounted may be
retained, but it does not become onboarding-eligible and cannot appear for the
first time through this operation.

### Exact Candidate Construction

After ordinary install, enable, activation, and connection reconciliation, the
application service may construct one candidate from the mounted host's exact
Branespace home and configured source roots. It uses the normal ADR-016 and
ADR-118 runtime loader. A caller cannot supply a path, module, entrypoint,
artifact revision, plugin identifier outside the closed set, or alternate
loader.

Before any runtime entrypoint import, the host narrows executable candidate
loading to the exact union of current loaded-plugin IDs and requested
onboarding IDs. This include set is derived from the mounted generation and
host-owned closed request mapping, never request data. Full source discovery
remains inert and available for exact contract-steward validation. The
ephemeral path uses the complete host-owned closed onboarding set as its
pre-import include set and cannot execute an activated outside-set entrypoint.

Candidate construction must prove all of the following before publication:

- every requested runtime is enabled, successfully activated, and loaded from
  its exact activation-matched manifest and staged artifact revision;
- source discovery, activation, import, entrypoint, provider-contract, and
  contribution validation report no failure for a requested runtime;
- every runtime already present in the mounted generation remains present with
  the same activated manifest digest and runtime artifact revision;
- every retained runtime has the same normalized non-callable contribution
  projection, including provider and handler identities, risk, contract
  sidecars, authority and resolver identities, runtime requirements, and any
  admitted worker or facet identity; callable object identity need not match
  because the exact staged artifact revision and contribution identity are the
  accepted trust limit;
- the candidate loaded-plugin set minus the current loaded-plugin set is a
  subset of both the exact requested onboarding runtimes and the closed
  onboarding set;
- no plugin is replaced, disabled, removed, or downgraded;
- the candidate contributes no app lifecycle hook, computer-resource resolver,
  mounted computer resource, or other facet whose admission requires a new
  mount, startup delivery, cleanup owner, or host generation.

The short-lived CLI/ephemeral path has no already-mounted generation to retain,
so its complete loaded-plugin set remains a subset of the closed onboarding
set. It cannot use durable activation alone to import an unrelated plugin.

A failure reported for an unrequested, non-loaded plugin does not enter the
delta and does not block an otherwise exact mounted expansion. That plugin may
not become loaded, be repaired, or replace a retained runtime through this
operation; requested and retained-plugin failures remain fatal. The ephemeral
path retains its whole-set closure and may tolerate only unrequested failures
belonging to that exact closed set.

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

Final apply expands the Agentic Engine, the local vector relevance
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

Onboarding may suggest and explicitly probe the local Ollama endpoint and list
models already exposed by that daemon. The coordinated 2026-10-25 ADR-081
amendment separately admits an explicit setup operation for installation,
startup and selected model acquisition. The transport-neutral application
service composes that registered capability with ordinary provider preparation;
authenticated HTTP exposes this transport-neutral operation. Merely selecting a
provider, expanding a generation, or failing a model probe never starts setup.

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

A blank local node can prepare an eligible model provider, discover available models, and
finish the Agentic defaults plus the first local spatial-neighborhood provider
in one Shell session. Activation remains inert; only the host-owned onboarding
command can request the separately validated process-local expansion. The cost
is one narrow generation mechanism and dynamic snapshot capture in application
endpoints. Generic hot reload, runtime replacement, plugin unload, general runtime
management, alternate spatial providers, and arbitrary plugin expansion remain
deliberately unavailable.
