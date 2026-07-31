# branespace.ai Project Blueprint

**Current hero tagline:**  
**Your personal AI operating space for agentic, multimodal human-machine collaboration.**

**Current thesis:**  
Designed for the agentic, multimodal, and embodied AI era, branespace organizes human intent, AI agents, software tools, and physical-world devices into a connected semantic space of persistent objects called branes. Through a new spatial GUI paradigm, it makes conversations, memory, artifacts, agents, and devices visible as part of the same living operating space.

---

## 1. Product Definition

branespace.ai is a local-first AI operating space/substrate. It is not merely a chatbot, agent framework, workflow builder, note app, or UI shell. It is an extensible personal AI environment where conversations, messages, files, generated artifacts, tools, memories, model calls, agent runs, devices, robots, and human relationships become persistent semantic objects called **branes**.

The long-term product direction is forward-looking but grounded:

- local-first ownership and privacy;
- plugin-oriented extensibility;
- agentic execution;
- multimodal input/output;
- spatial semantic GUI;
- personal memory with retrieval decay;
- model/provider/runtime/channel separation;
- remote job execution across user-owned devices;
- optional braneID identity layer;
- robotics/peripheral connectors through plugins;
- future artifact/plugin/skill economy.

branespace should be architecturally open to AGI/post-AGI futures without claiming to be AGI.

---

## 2. Core Metaphor: Branes

A **brane** is a persistent semantic object with identity, provenance, relations, embeddings, lifecycle state, permissions, and optional behavior.

Examples of branes:

- conversation;
- message;
- generated artifact;
- file;
- memory;
- tool;
- plugin;
- agent;
- job;
- run;
- move;
- model;
- device;
- robot;
- sensor stream;
- human contact;
- braneID;
- generated mini-app;
- workflow / Weave Program.

The spatial GUI is a low-dimensional projection of a higher-dimensional cognitive/computational state. Users do not merely browse chat history; they navigate a living semantic space.

branespace is not built around chat, agents, tools, models, files, or plugins as separate product silos. Its deeper abstraction is the **brane**: a persistent semantic object that can represent a conversation, message, memory, artifact, agent run, model, tool, plugin, device, robot, human contact, generated app, or future physical-world interface. This means plugins do not merely add features to branespace; they introduce new kinds of branes, capabilities, relations, surfaces, and behaviors into a unified local-first operating space. The result is an AI environment where digital work, human intent, machine intelligence, software tools, and embodied devices can all become visible, governable, retrievable, and connected through the same semantic substrate.

---

## 3. Architectural Mantra

> Small kernel. Durable events. Branes everywhere. Capabilities before actions. Plugins before features.

This mantra should guide every early coding decision.

The kernel must stay abstract, invisible, and stable. It is the core from which all project complexity arises through plugins. A stable kernel with minimal long-term change is what keeps the codebase future-proof and allows the entire product experience to be implemented as plugins, projections, capabilities, and branes.

The first 10% of the project is the architecture-defining phase. Code entropy must remain at the absolute minimum. Every uncertain abstraction, unnecessary dependency, misplaced responsibility, or shortcut added now can become structural debt that later systems grow around. In this phase, prefer fewer primitives, clearer boundaries, explicit state machines, and tests over speed or feature breadth.

---

## 4. Non-Negotiable Principles

### 4.1 Local-first by default

User data lives locally unless explicitly synced, shared, or offloaded.

Local-first does not mean local-only. Large artifacts may be mirrored or offloaded to user-selected storage providers such as local sync folders, S3-compatible storage, Cloudflare R2, Azure Blob, Google Cloud Storage, OneDrive, WebDAV, or custom backends.

### 4.2 Microkernel architecture

The kernel owns only abstract primitives and safety boundaries.

The kernel owns:

- event ledger;
- brane registry;
- relation registry;
- plugin manifest loader;
- capability registry;
- permission broker;
- settings registry;
- secret references/vault integration;
- object store abstraction;
- job/run/move queue;
- internal event bus;
- durable projections;
- audit log;
- transport-neutral service contracts for local surfaces such as CLI, HTTP,
  WebSocket, and future shells.

Concrete product features are plugins. If concrete behavior can be implemented as a plugin, projection, runtime adapter, storage backend, channel, UI surface, or capability provider, it should stay out of the kernel. The kernel may define interfaces, registries, state machines, policies, events, and durable primitives; it should not absorb feature behavior merely because doing so is convenient.

### 4.3 Event ledger as truth

Raw events are canonical. Other tables are projections, indexes, caches, summaries, layouts, or derived representations.

### 4.4 Capability-based security

Agents and plugins request capabilities. The kernel evaluates policy.

Examples:

- `filesystem.read`
- `filesystem.write`
- `shell.exec`
- `browser.click`
- `web.search`
- `model.infer`
- `artifact.upload`
- `robot.observe`
- `robot.actuate`
- `channel.send_message`

### 4.5 Plugin boundaries are real

First-party features must dogfood the plugin system. The kernel should be able to start with all feature plugins removed and still show a blank shell/health surface.

### 4.6 Settings and secrets are kernel concepts

API keys are secrets, not preferences. Preferences may reference secrets but must not contain secret values.

### 4.7 Durable agentic execution

Long-running tasks must not depend on the browser tab staying open. Jobs, runs, moves, leases, checkpoints, cancellations, and state transitions must be persisted.

### 4.8 Entropy discipline

The early kernel must be protected from drift. Do not add a dependency, table, service, abstraction, or import path unless it strengthens the event/brane/relation/capability/policy substrate. If a feature pressures the kernel to become concrete, extract the smaller interface and push behavior outward into a plugin or projection.

---

## 5. High-Level Architecture

```text
┌───────────────────────────────────────────────────────────────┐
│                        Branespace Shell                        │
│  SolidJS overlays, Three.js semantic sky, plugin UI surfaces   │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                         Channel Layer                          │
│  local UI, CLI, voice, WhatsApp, iMessage, email, robots, APIs │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                    Capability Microkernel                      │
│  plugins, permissions, settings, secrets, events, object store │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                         Brane Model                            │
│  branes, relations, artifacts, memories, profiles, devices     │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                    Causal Weave Runtime                        │
│  jobs, runs, moves, workers, relation weave, checkpoints       │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                  Context Compiler + Memory                     │
│  retrieval, decay, summaries, privacy filters, token budgets   │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                         Model Router                           │
│  provider, model, runtime, cost, privacy, modality routing     │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                          Data Plane                            │
│  SQLite, object store, vector index, FTS, semantic edges       │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                    Networking + braneID Layer                  │
│  device mesh, remote jobs, channel gateways, agent-to-agent    │
└───────────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────────────────────────────────────┐
│                    Embodiment / Peripheral Layer               │
│  ROS 2, MQTT, cameras, sensors, robots, smart home, IoT        │
└───────────────────────────────────────────────────────────────┘
```

---

## 6. Core Kernel Primitives

- **Event:** append-only record that something happened.
- **Brane:** persistent semantic object.
- **Relation:** typed, weighted, versioned n-party relation among branes/events/runs/goals/artifacts/devices/etc.
- **Capability:** named action/resource requested by plugins, agents, runtimes, or channels.
- **Policy:** rules for privacy, security, budget, identity, channel trust, and physical-world safety.
- **Job:** inbound unit of work.
- **Run:** durable agentic process.
- **Move:** atomic cognitive/action step within a run.
- **Plugin:** installable extension that registers capabilities, migrations, UI, tools, providers, channels, or runtimes.
- **Object:** content-addressed blob, usually stored outside SQLite.
- **Object location:** where a content-addressed object exists locally or remotely.

---

## 6.1 Inter-Plugin Communication Model

Plugin communication is a kernel-level architectural concern. branespace must
avoid direct plugin-to-plugin coupling. Plugins communicate through the
Interaction Membrane: a small kernel boundary that mediates events, branes,
relations, capabilities, projections, policies, and streams.

The sanctioned communication modes are:

1. **Events** - durable facts that something happened.
2. **Capabilities** - policy-gated requests to do something.
3. **Branes** - persistent semantic objects that plugins create, enrich, render, or operate on.
4. **Relations** - typed, weighted, versioned n-party connections among branes, events, runs, tools, devices, policies, and artifacts.
5. **Projections** - derived read models over canonical truth.
6. **Streams** - transient high-frequency channels for tokens, audio, video, telemetry, and similar data.

Plugins should depend on contracts, not implementations. A plugin may require a
capability, brane type, event type, relation type, projection, or stream
contract. Hard dependencies on specific plugins should be rare and explicitly
justified.

Capability risk is part of the runtime registered capability/provider
descriptor, not caller input and not a source-only versioned contract package.
Callers request a capability by name; they do not provide the effective risk
class for the request. The kernel derives policy from the registered descriptor
so callers cannot downgrade high-impact actions by mislabeling them as low-risk.

Source manifests may declare exact versioned capability packages that bind a
steward, semantic profile, request schema, and response schema, and plugins may
reference exact package digests as provider or consumer compatibility claims.
These declarations are inert. Resolving one proves neither runtime-provider
conformance, source trust, activation, authority, binding, nor selection; those
remain separate host-mediated contracts.

An activated provider may separately declare an exact source package through a
host-enriched runtime sidecar. The host binds that sidecar to the provider id,
activated manifest digest, and a content-derived revision over a bounded
manifest-declared artifact set. Revision-pinned Python modules execute from the
verified byte snapshot, not from mutable plugin source or a later pathname
read. Sidecars remain identity claims rather than semantic proof, authority,
selection, or binding; a later operation-specific contract must opt into their
enforcement explicitly.

Plugin manifests do not grant permissions. Capability requirements declare
request intent only; durable permission grants are local-node policy state.

Capability dependency satisfiability is separate from runtime provider routing.
Multiple enabled plugins may validly provide the same capability contract, such
as model inference or chat. Preflight may check that at least one activation-
valid, dependency-satisfiable provider candidate exists, but it must not choose
a provider, register active providers, grant permissions, or treat
multi-provider coexistence as an activation error. A provider candidate whose
own required capabilities are unavailable must not satisfy downstream consumers.
Preflight dependency solving is a bounded fixed-point check over the finite set
of activation-valid candidates. Self-provided requirements and mutual capability
cycles may be contract-satisfiable in preflight, but that does not prove
activation order or runtime startup safety. Future capability routing must
support explicit provider selection, user/workspace/brane defaults, and
role-specific bindings such as fast summarization model, strong reasoning model,
vision model, embedding model, or local-only model for the same consuming plugin.

The kernel should enforce idempotency, causal chain tracking, versioned schemas,
policy checks, audit events, and loop guards as those subsystems are introduced.
Automatic plugin reactions should be monotonic whenever possible: they should
add events, branes, relations, observations, projections, or artifact versions
rather than silently removing or rewriting truth. Non-monotonic actions such as
deletion, external messaging, permission revocation, financial actions,
contradiction resolution, or physical-world actuation require stronger
coordination and policy.

The goal is to prevent plugin entropy. Plugins do not talk to each other as
private services; they project new facts, capabilities, relations, and behaviors
into the shared brane space.

---

## 7. Data Strategy

### 7.1 SQLite as canonical local database

Use SQLite for canonical local metadata, events, settings, job/run/move state, plugin registry, branes, relations, and projections.

Use rollback-journal `DELETE` mode and careful indexing for the current runtime
baseline. WAL requires an explicit fixed SQLite runtime and concurrency
conformance proof before activation. Avoid storing large binary artifacts in
SQLite.

### 7.2 Content-addressed object store

Use object IDs based on content hash.

```text
object_id = sha256(content)
```

Objects may have multiple locations:

- local object store;
- local cache;
- sync folder;
- S3/R2/Azure/GCS/WebDAV/custom storage;
- encrypted remote mirror.

### 7.3 Vector search abstraction

Start with SQLite + vector extension if available and fast enough. Keep the vector store behind an abstraction. Embeddings and vector indexes are derived projections, never truth.

### 7.4 Semantic projections

The 3D scene should use precomputed semantic edges and layouts. It should not run vector search inside the animation loop.

---

## 8. Local Data Layout

### 8.1 Foundational local layout

Milestone 0 introduced this layout, which remains the current local-node base:

```text
~/.branespace/
  config/
  data/
    branespace.sqlite3
  objects/
  plugins/
    installed/
    enabled/
  runs/
  secrets/
  logs/
```

SQLite is currently stored at `~/.branespace/data/branespace.sqlite3`.
The current schema includes the event ledger, brane registry,
relation registry, settings, jobs, runs, and moves.

### 8.2 Future target layout

Later milestones may expand the local layout toward:

```text
~/.branespace/
  data/
    branespace.sqlite3
  objects/
    sha256/
  object-cache/
  indexes/
    vectors/
    fts/
    semantic-edges/
  vault/
    local-vault.db-or-files
  plugins/
    installed/
    disabled/
    cache/
  sandboxes/
    workspaces/
  models/
    manifests/
    local/
  logs/
  exports/
```

---

## 8.3 Source Package Boundaries

The source layout separates the abstract kernel from persistence adapters,
bootstrap-only startup code, inbound surfaces, and process composition:

```text
branespace/
  app/                 # CLI, app services, process entrypoints, runtime inspection
    services/          # transport-neutral application service composition
  bootstrap/           # built-in local bootstrap code required before plugins exist
    adapters/
    home/
  surfaces/            # inbound access surfaces, including the local HTTP surface
    http/
  kernel/              # domain objects, ports, and use-case services
    domain/
    ports/
    services/
  data_layer/          # persistence/database adapters only
    sqlite/

plugins/               # repo-local plugin source catalog; not a Python package
shell/                 # future human-facing shells, including shell/web
```

All SQL, SQLite imports, migrations, and database routines must remain inside
`branespace/data_layer`. The kernel may define ports and services, but must not
import `app`, `bootstrap`, `surfaces`, or `data_layer`.

`branespace/bootstrap` contains built-in local bootstrap implementations needed
before plugins exist, such as home directory initialization, an empty secret
vault stub, and the local filesystem object store. Bootstrap is a narrow
exception, not a concrete integration catalog. Provider-specific storage,
models, channels, devices, robotics, cloud, and external-service integrations
belong in plugins.

`branespace/surfaces` contains inbound access surfaces into the local node.
HTTP, WebSocket, future desktop shells, and similar protocol/UI boundaries live
there when introduced. Surfaces map external input into transport-neutral
queries, commands, streams, services, or capability boundaries. They must not
compose SQLite, bootstrap implementations, concrete feature plugins, or worker
execution directly.

`branespace/app` remains the composition root. Application services under
`branespace/app/services` may wire concrete adapters, runtime discovery,
transactions, and kernel services into transport-neutral operations. They must
not own kernel/domain rules or format CLI/HTTP responses. Server entrypoints
under `branespace/app/server` may wire `surfaces/http` to bootstrap, data-layer,
and kernel services. Uvicorn or similar process runners belong there, not in the
kernel or route modules.

Top-level `plugins/` is a repo-local plugin source catalog. It is not a Python
package and must not contain `plugins/__init__.py`. Branespace source modules
must not import `plugins` or `plugins.*`. Source discovery reads `plugin.json`
files as data from explicitly supplied roots and must not import plugin runtime
modules.

Status/doctor composition may inspect explicitly supplied plugin source roots
and report source-discovered manifest counts, invalid manifests, duplicate
canonical IDs, installed/enabled/activated/runtime-loaded lifecycle counts,
durable permission grant counts, declared capability catalog counts, declared
plugin contract counts, declared settings schema counts, and active capability
provider counts. Declared capabilities, brane types, relation types, event
types, projections, streams, and settings schemas are inert catalog data until a
later explicit activation/runtime subsystem makes them operational. Status must
not infer source roots from the repository root, and source manifest
declarations must not become active capability providers, active setting
validators, or active settings writes. The in-kernel active provider registry is
explicitly `ActiveCapabilityRegistry`; it must not be populated from source
discovery or declared capability catalogs.

Installed, enabled, disabled, and activated plugin states are durable
local-node lifecycle facts. They are not inferred from source catalog
directories. Runtime loading is a separate process-local phase performed only
for activated plugins and must not be implied by installation, enablement, or
source discovery.

Activation preflight may validate inert prerequisites for enabled plugins,
including activation-phase manifest validity, source identity/version match,
declared capability dependency satisfiability, and declared plugin migration
file presence. It must not import runtime modules, read migration contents, run
plugin migrations, parse plugin SQL, register active capability providers, grant
permissions, or record activation/runtime-loaded state.

Activation is event-backed contract admission only. It appends activation phase
events and derives current activation status from those events plus explicit
source manifests. It does not load runtime code, register active capability
providers, execute plugin SQL, grant permissions, enforce settings schemas, or
create a phase-status table.

Top-level `shell/` is reserved for future human-facing shell source such as
`shell/web`. The Web Shell is not part of the Python package, not the kernel,
and not durable truth.

## 9. Runtime: Causal Weave

The default durable agentic runtime family is called **Causal Weave Runtime**.
Core owns its generic Job/Run/Move, event, relation, capability, policy,
authority, revocation, and inspection substrate. Concrete planning,
orchestration, delegation, reflection, and strategy behavior is supplied by
agentic-engine plugins rather than embedded in the kernel.

The mathematical relation structure is called **Relation Weave**.

Runtime loop:

```text
inbound event
→ create job
→ select runtime
→ create run
→ compile context
→ create initial moves
→ workers claim moves
→ execute capability/model/tool calls
→ validate outputs
→ persist events/checkpoints
→ update Relation Weave
→ schedule next moves
→ complete/suspend/ask user/fail/cancel
```

Workers emit observations, proposals, artifacts, validations, questions, hazards, or completions. The orchestrator decides which proposals become official next moves.

Agent-runtime profiles may compose multiple agents, models, tools,
memory strategies, and computer resources only through finite typed roles with
explicit operation bindings, authority, risk, lifetime, revocation, and causal
provenance. Concrete memory strategies and computer-resource providers for
local hosts, containers, sandboxes, remote machines, cloud compute, and future
resource types are plugins. Engine-local protocols, abstract classes,
registries, and input seams are adapter implementation details, not kernel
contracts or ambient authority.

ADR-122 admits `computer.execute` as a critical independently provided
computer-resource capability. Trusted-host execution uses exact executable,
arguments, and cwd contracts; binds one immutable resource, principal,
platform, provider artifact, policy, and supervised or finite Run-delegated
authority; and makes an explicit `containment=none` claim. POSIX argv and
Windows CreateProcess argument transport have distinct semantic identities.
An unavailable isolated resource never falls back to trusted-host execution,
and execution output is not automatically a durable artifact.

ADR-122's accepted companion fixes only the first direct-supervised product
path. A runtime resource resolver exposes a safe descriptor while exact
provider and physical-resource binding stays private. One durable challenge is
approved by an out-of-band `local.cli` controlling terminal over a token-keyed
exact plan, then consumed with metadata-only intent before one provider call.
Raw HTTP cannot self-approve, only HTTP execute is idempotent, and an unknown
outcome durably quarantines every alias of the same physical resource. An
execution callback remains unregistered until a dedicated single-purpose
provider supervisor proves exclusive payload-child custody.

ADR-123 adds a separate finite Run-delegated consumer of that same mounted
resource, supervisor, physical lock, and quarantine spine. The agent engine
never imports or selects a computer provider. Each approved predicate either
delegates its matching operations for the finite Run or requires a trusted
pre-effect CLI/Web Shell approval. Validated results always terminalize their
admitted Moves and return automatically only while the same callback and
worker remain live and unfrozen and the delegation remains non-revoked; any
later inference remains fixed to the Run's exact model/provider/egress
binding. No per-output approval, Core content classification, generic role
invoker, or plugin-code containment is implied.

---

## 10. Weave Programs

A **Weave Program** is a generated or hand-written orchestration artifact.

Rules:

- It is itself a brane.
- It can be inspected, versioned, reused, branched, and replayed.
- It cannot directly access dangerous tools.
- It requests kernel capabilities.
- It can spawn agents/runs/moves.
- It checkpoints state.
- It has explicit budgets and permission scopes.

---

## 11. Memory

Memory is a plugin family, not a private subsystem of the kernel or the default
agentic engine. Core owns only shared versioned memory contracts and durable
identity/provenance through branes, events, relations, capabilities, and
policies. Replaceable memory plugins own extraction, retrieval, ranking,
consolidation, decay, indexing, and context-contribution strategies. Multiple
strategies may coexist under explicit multiplicity and binding rules.

ADR-121 permits one plugin's retained Memory corpus and embeddings to be
authoritative only inside that exact typed service. They are not automatically
shared branespace truth; other plugins use explicit `memory.observe` and
`memory.recall` contracts, and the agentic engine—not Core or the final model
provider—chooses recalled contributions for context.

Memory types:

- episodic memory: what happened;
- semantic memory: what is believed to be true;
- procedural memory: how the user likes things done;
- affective/priority memory: what matters.

Memory must include provenance, confidence, sensitivity, usage count, last-used time, decay rate, and contradiction tracking.

Forgetting should usually mean **retrieval decay**, not binary deletion.

---

## 12. UI/UX Direction

The UI should feel radically simple but conceptually deep:

- semantic 3D sky/space;
- prompt input;
- overlay conversation windows;
- persistent brane objects;
- traditional fallback lists;
- branch icons on messages;
- run monitor;
- settings/onboarding;
- plugin UI surfaces.

Core UX concepts:

- focused-message gravity;
- semantic neighborhoods;
- conversation branching;
- incognito conversations;
- ephemeral conversations;
- spatial memory;
- semantic lenses.

Frontend stack:

- TypeScript;
- SolidJS;
- Three.js;
- SCSS/CSS variables;
- Web Components for plugin boundaries;
- sandboxed iframes for untrusted/generated apps.

---

## 13. Channels, Networking, and braneID

Channels are plugins.

Examples:

- local UI;
- CLI;
- voice;
- email;
- WhatsApp;
- iMessage;
- Telegram;
- Signal;
- Slack;
- Discord;
- Matrix;
- SMS;
- webhook;
- robot telemetry.

Device mesh expectations:

1. User devices can find each other.
2. Agents can run jobs on other user-owned machines.
3. Mobile devices can communicate with home branespace.
4. External channels can reach branespace under restricted permissions.
5. Trusted people’s agents can cooperate with consent.
6. Families/teams can share intentional spaces without becoming a social network.

braneID is the identity layer for humans, agents, devices, families, teams, organizations, and shared spaces.

---

## 14. Robotics / Embodiment

Robotics and physical-world connectors are plugins.

Abstract capability types:

- `sensor.observe`
- `sensor.stream`
- `actuator.command`
- `actuator.stop`
- `robot.telemetry`
- `robot.plan_motion`
- `robot.simulate`
- `robot.execute_motion`
- `camera.capture`
- `microphone.listen`
- `speaker.speak`
- `device.status`
- `device.configure`

Physical-world actuation must have stricter permissions than ordinary software automation.

---

## 15. Security Model

Risk classes:

- low;
- medium;
- high;
- critical;
- physical.observe;
- physical.simulate;
- physical.actuate;
- physical.emergency_stop.

High-impact actions require explicit approval:

- delete files;
- send external messages;
- spend money;
- commit/push code;
- install packages globally;
- access private keys;
- read browser cookies;
- run shell outside sandbox;
- share private data externally;
- operate another user’s branespace;
- physical-world actuation.

---

## 16. MVP Milestones

### Milestone 0: Blank kernel / plugin substrate

Deliverables:

- repository scaffold;
- CLI;
- local data directory initialization;
- SQLite connection and migrations;
- event ledger;
- brane registry;
- relation registry;
- settings registry;
- secret reference abstraction;
- plugin manifest loader;
- capability registry;
- permission broker;
- object store abstraction;
- job/run/move tables and services;
- internal event bus;
- health/status endpoint;
- tests.

Do not build chat, models, memory, embeddings, 3D scene, channels, robotics, cloud register, or marketplace in Milestone 0.

### Milestone 1: Core plugins as dogfood

- `core.chat`
- `core.scene`
- `core.models.openai`
- `core.models.ollama`
- `core.settings`
- `core.artifacts`

Goal: first conversation, first brane, first model call, first artifact, first 3D object.

### Milestone 2: Semantic space

- embeddings abstraction;
- semantic edges;
- layouts;
- focused-message gravity;
- conversation branching;
- incognito conversations.

### Milestone 3: Causal Weave Runtime

- jobs;
- runs;
- moves;
- leases;
- workers;
- checkpoints;
- cancellation;
- stream reconnect;
- run monitor UI.

ADR-116's first accepted profile is a bounded synchronous
one-Job/one-Run/one-Move model-only `agent.run` conformance proof while the
project remains in Milestone 1 substrate dogfooding. Its cardinality is not the
kernel's agent-runtime model. This sequencing exception does not start or
complete Milestone 3 or admit tools, workers, leases, checkpoints,
cancellation, recovery, or run-monitor UI. Agent-engine plugins own dynamic
loops, decomposition, and move count. ADR-121 adds a distinct fixed
Memory-aware profile without changing that model-only identity. Profiles may
compose multi-agent, memory, tool, and computer-resource roles only through
versioned typed bindings and plugin implementations; concrete strategies do
not become kernel behavior. ADR-122 accepts the independent computer execution
provider contracts without changing either fixed agent profile. Its
direct-supervised companion creates no Job, Run, or Move.

ADR-123 separately admits the synchronous
`agent.run.sequential.trusted_host.v1` architecture over one exact leaf model,
optional correlated Memory, and one finite trusted-host computer delegation.
The engine owns dynamic sequencing and semantic verification; Core has no
Move/token/cost/time strategy. Trusted CLI or host-owned Web Shell presenters
approve the outer plan, selected predicates may require pre-effect operation
approval, and known computer results terminalize their admitted Moves before
conditional automatic delivery to the still-live bound worker/model path. Its
clean-exec worker is killable but remains trusted same-user code with no
containment, restart resumption, lease, or checkpoint. Acceptance does not by
itself publish the ADR-117 capability-contract package.

### Milestone 4: Context Compiler + Memory

- retrieval;
- summaries;
- memory extraction;
- memory decay;
- privacy-aware context policies;
- user memory editor.

### Milestone 5: Weave Programs

- generated orchestration artifacts;
- reusable workflows;
- verifier/reviewer patterns;
- capability-gated execution.

### Milestone 6: Channels + Device Mesh

- local network discovery;
- device identities;
- remote job execution;
- first channel plugin.

### Milestone 7: Embodiment Connectors

- observe-only robot/device adapter prototype;
- camera/sensor branes;
- telemetry branes;
- strict physical-world permissions.

### Milestone 8: Cloud Register

- braneID;
- rendezvous;
- plugin/artifact registry;
- optional relay;
- signed packages.

---

## 17. First Codex Implementation Strategy

Do not ask Codex to build branespace in one pass.

Ask for tiny slices:

1. project skeleton + CLI;
2. local data directory layout;
3. SQLite connection + migrations;
4. event ledger;
5. settings registry;
6. secret references;
7. plugin manifest validation;
8. capability registry;
9. permission broker;
10. object store abstraction;
11. job/run/move primitives;
12. health endpoint;
13. tests.

First prompt should explicitly forbid frontend, chat, model calls, agents, embeddings, and 3D scene.

---

## 18. Architecture Decisions

The initial ADR list below is historical planning context. The authoritative
decision corpus is `docs/adr/`, including explicit amendment and supersession
metadata. The project is currently in Milestone 1 substrate dogfooding, not the
blank Milestone 0 implementation phase.

ADR governance is defined only by `docs/adr/README.md`; this blueprint is not a
second decision register. Numbered ADRs are reserved for durable architecture
choices. Design exploration, implementation plans, audits, acceptance matrices,
smoke paths, and rollout evidence remain supporting records.

Removed pre-release ADR identities are permanently reserved in
`docs/adr/LEGACY-MAP.md`; exact historical text resolves through the baseline
tag named there. Current architecture work cites retained anchors, while
historical supporting records may preserve old references as evidence of the
repository state they described.

Initial planned ADR topics included:

- Artifacts are content-addressed files with SQLite metadata.
- Embeddings are derived projections, not source of truth.
- The kernel is a plugin/capability microkernel.
- The built-in agent runtime is the Causal Weave Runtime.
- External agent frameworks are adapter/plugin boundaries, not internal architecture.
- Frontend uses TypeScript, SolidJS, Three.js, and framework-neutral plugin UI boundaries.
- Local-first is default; cloud register is optional.
- All high-impact actions require capability-gated approval.
- Every agent run is durable, replayable, cancellable, and auditable.
- Settings, secrets, model preferences, and profile identity are kernel concepts.
- API keys are secrets, not preferences.
- Plugin architecture begins at Milestone 0.
- Storage is content-addressed and local-first, with multiple object locations.
- Vector search is abstracted.
- Channels are plugins.
- Device mesh supports remote job execution across user-owned branespace nodes.
- braneID is the identity layer.
- Robotics/peripherals are embodiment plugins with stricter physical-world permissions.
- Weave Programs are persisted, inspectable, resumable, capability-gated branes.
- Conversations support context/memory policies, incognito mode, ephemeral mode, and branching.
- Plugins project into brane space; they do not merely add isolated features.
- The first 10% of the project must protect kernel stability and minimize code entropy.

---

## 19. Product North Star

**Your personal AI operating space for agentic, multimodal human-machine collaboration.**

Designed for the agentic, multimodal, and embodied AI era, branespace organizes human intent, AI agents, software tools, and physical-world devices into a connected semantic space of persistent objects called branes. Through a new spatial GUI paradigm, it makes conversations, memory, artifacts, agents, and devices visible as part of the same living operating space.

This north star remains local-first and plugin-oriented: everything important becomes a brane, and the kernel stays small while concrete integrations live behind plugin and capability boundaries. The distinctive edge is not that branespace has plugins; many systems can add plugins. The edge is that plugins project new capabilities, object types, relations, surfaces, devices, runtimes, and behaviors into a shared semantic brane space governed by a small durable kernel.
