# AGENTS.md — branespace.ai Codex Instructions

## Project Identity

**Product name:** branespace.ai  
**Hero tagline:** Your personal AI operating space for agentic, multimodal human-machine collaboration.

**Core thesis:** Designed for the agentic, multimodal, and embodied AI era, branespace organizes human intent, AI agents, software tools, and physical-world devices into a connected semantic space of persistent objects called branes. Through a new spatial GUI paradigm, it makes conversations, memory, artifacts, agents, and devices visible as part of the same living operating space.

## Read First

Before making changes, read:

1. `BRANESPACE_PROJECT_BLUEPRINT.md`
2. `README.md`
3. `docs/adr/README.md`
4. Only the governing and task-specific ADRs identified from that register

## North Star

branespace.ai is a local-first AI operating space/substrate. It is not merely a chatbot, not merely an agent framework, and not merely a workflow builder. It is a small, plugin-oriented microkernel for persistent semantic objects called branes.

The system should remain architecturally open to future AGI/post-AGI possibilities, multimodal world models, robotics, personal devices, and human/agent cooperation, but product copy should avoid unsupported AGI claims.

## Architectural Mantra

**Small kernel. Durable events. Branes everywhere. Capabilities before actions. Plugins before features.**

## Kernel Invariant

The kernel must stay abstract, invisible, and stable. It is the core from which all project complexity arises through plugins. A stable kernel with minimal long-term change is what keeps the codebase future-proof and allows the entire product experience to be implemented as plugins, projections, capabilities, and branes.

If concrete behavior can be implemented as a plugin, projection, runtime adapter, storage backend, channel, UI surface, or capability provider, keep it out of the kernel. The kernel may define interfaces, registries, state machines, policies, events, and durable primitives; it must not absorb feature behavior merely because doing so is convenient.

## Brane-Centered Plugin Architecture

branespace is not a gateway with plugins added on top, and it is not a chatbot with tools attached. The kernel must be organized around the **brane** abstraction. A brane is a persistent semantic object that can represent conversations, messages, memories, artifacts, tools, plugins, models, jobs, runs, moves, devices, robots, human contacts, generated apps, and future physical-world interfaces.

Plugins must not merely extend the application with isolated features. Plugins should register capabilities, object types, relations, UI surfaces, storage backends, runtimes, channels, or device interfaces that project into the shared brane space. First-party features must follow the same rule. Chat, memory, model providers, browser control, channels, robotics connectors, generated apps, and the 3D scene are not kernel concepts; they are plugin-provided projections over the event, brane, relation, capability, and policy substrate.

Plugins do not simply add features; plugins introduce new ways for branes to exist, relate, act, render, synchronize, and interact with the world.

## Inter-Plugin Communication

Plugins must not communicate through direct imports, hidden globals, shared mutable state, private service calls, or private knowledge of each other's implementation. Plugin interaction must be mediated by the kernel through stable primitives: events, branes, relations, capabilities, projections, policies, and streams.

A plugin may append events, register or request capabilities, create branes through kernel services, create typed relations, publish or consume projections, subscribe to contract patterns, and emit durable outputs through a kernel-mediated outbox when that subsystem exists.

A plugin must not import another plugin's runtime module directly, call another plugin's internal service directly, mutate another plugin's tables directly, bypass the capability registry, or depend on a concrete provider when a capability contract is sufficient.

Plugin communication is contract-based, not implementation-based. Capabilities, events, brane types, relation types, projections, and streams must be named, versioned where needed, schema-described where appropriate, and policy-gated where risk requires it. Capability risk must come from the registered capability contract, not from the caller requesting the capability.

Prefer:

```text
plugin -> kernel contract -> provider plugin
```

Avoid:

```text
plugin -> concrete plugin implementation
```

When in doubt, communicate by creating durable facts through events, branes, and relations rather than by adding direct calls.

## Non-Negotiable Principles

1. **Local-first by default.** User data lives locally unless explicitly synced, shared, or offloaded.
2. **Microkernel first.** The kernel owns abstract primitives. Concrete behavior belongs in plugins.
3. **Event ledger as truth.** Append-only events are canonical. Tables, indexes, summaries, memories, layouts, and embeddings are projections.
4. **Everything meaningful is a brane.** Conversations, messages, artifacts, memories, agents, runs, tools, devices, people, robots, plugins, and generated apps should be representable as branes.
5. **Capability-based security.** Agents and plugins request capabilities. The kernel evaluates policy.
6. **Secrets are not settings.** API keys and tokens must never be stored as ordinary settings values.
7. **Durable agentic runtime.** Jobs, runs, and moves must survive UI refreshes and process restarts where possible.
8. **Plugin boundaries must be real.** First-party features must dogfood the plugin/capability system.
9. **Code entropy must stay near zero.** In the first 10% of the project, every uncertain abstraction, unnecessary dependency, misplaced responsibility, or shortcut can become structural debt that is difficult or impossible to remove later.
10. **No premature frontend complexity.** Do not build the 3D scene before the kernel substrate works.
11. **No premature distributed complexity.** Build one robust local node before device mesh, channels, register, or marketplace.

## Core Kernel Primitives

- Event
- Brane
- Relation
- Capability
- Policy
- Job
- Run
- Move
- Plugin
- Setting
- Secret reference
- Object
- Object location

## Preferred Stack

### Backend

- Python
- FastAPI or Starlette when HTTP server is needed
- SQLite as canonical local database
- Pydantic for schemas
- unittest for the current test suite; adopt pytest only deliberately
- ruff for lint/format
- uv for project/package management when practical

### Frontend, later milestones only

- TypeScript
- SolidJS
- Three.js
- SCSS/CSS variables
- Web Components for plugin UI boundaries
- sandboxed iframes for untrusted/generated app surfaces

Do not introduce React, Angular, Redux, Celery, Redis, RabbitMQ, Temporal, or external services unless explicitly requested.

## Coding Rules

- Keep the kernel boring, deterministic, and testable.
- Prefer small modules with clear interfaces.
- Add tests with each meaningful change.
- Run the relevant tests before reporting completion.
- Avoid adding dependencies without clear justification.
- Never log secrets.
- Avoid hiding architectural decisions in incidental code.
- Before adding anything to the kernel, decide whether it truly belongs in the kernel or should be a plugin, projection, adapter, capability provider, or test-only helper.
- If a requested change increases kernel scope, prefer the smaller abstraction and document the reason.
- Use explicit state machines for jobs, runs, moves, plugins, and permissions.
- Do not implement features that bypass the capability registry.
- Do not implement AGI marketing copy or claims in product-facing files unless explicitly requested.

## Architecture Decision Discipline

- Before creating a numbered ADR, apply the admission gate in
  `docs/adr/README.md`.
- Prefer clarifying or narrowly amending an existing decision over allocating a
  new number.
- Design exploration, feasibility notes, implementation plans, audits,
  acceptance matrices, smoke paths, rollout gates, and release evidence are
  supporting records, not ADRs.
- `Proposed` ADRs are never implementation or production authority.
- Keep ADRs focused on one durable choice and its tradeoffs. Put exact schemas,
  algorithms, limits, vectors, and rollout sequences in at most one explicitly
  named companion.
- Update the decision spine, reciprocal amendment/supersession metadata, and
  structural corpus checks whenever an ADR status or governing relationship
  changes.
- Do not treat files under `docs/superpowers/specs/` or
  `docs/superpowers/plans/` as authority unless an Accepted ADR incorporates one
  exact file as its normative companion.
- Resolve removed ADR identities through `docs/adr/LEGACY-MAP.md` and its exact
  baseline tag. Never reuse a reserved number, cite a removed ADR as current
  authority, or mass-rewrite historical specs merely to replace an old path.

## Package Boundaries

Current and reserved source layout:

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

Rules:

- SQL, SQLite imports, migrations, and database routines live only under `branespace/data_layer`.
- `kernel` must not import `branespace.app`, `branespace.bootstrap`, `branespace.surfaces`, or `branespace.data_layer`.
- `data_layer` must not import `branespace.app` or `branespace.bootstrap`.
- `bootstrap` may import kernel domain objects and ports, but must not import `branespace.app` or `branespace.data_layer`.
- `surfaces` contains inbound ways to access the local node, such as HTTP, WebSocket, and future shell surfaces.
- `surfaces/http` may import transport-neutral kernel domain objects, ports, service protocols, and DTO/schema adapters, but must not import `branespace.app`, `branespace.bootstrap`, `branespace.data_layer`, or feature plugins directly.
- `app` is the composition/entrypoint layer that wires kernel services to data-layer, bootstrap, and surface implementations.
- `app/services` contains transport-neutral application services. These services may compose concrete adapters, runtime discovery, transactions, and kernel services into callable operations, but must not own kernel/domain rules or format CLI/HTTP responses.
- `app/server` is the server process composition root when HTTP is introduced.
- Top-level `plugins/` is a repo-local source catalog. It must not contain `plugins/__init__.py`; branespace source modules must not import `plugins` or `plugins.*`.
- Plugin source discovery reads `plugin.json` files as data from explicitly supplied roots and must not import plugin runtime modules.
- Top-level `shell/` is reserved for future human-facing shell source such as `shell/web`; shell source is not part of the Python package.
- Bootstrap adapters are allowed only for blank local-node startup before plugins exist.
- Provider-specific integrations such as S3, Azure Blob, R2, WebDAV, model providers, channels, devices, or robotics must be plugins, not bootstrap adapters.
- HTTP is an inbound surface, not a generic adapter and not kernel architecture.

## Early-Phase Discipline

Treat the first 10% of branespace as an architecture-defining phase. Move slowly, keep code entropy at the absolute minimum, and avoid speculative structure. A small amount of disorder introduced now can become permanent because later systems will grow around these first boundaries.

When implementing, prefer:

```text
small explicit primitive > clever abstraction
plugin boundary > kernel convenience
durable event > hidden state
capability request > direct action
projection > mutation of truth
testable boring code > impressive but unstable code
```

If a task feels ambiguous, do not broaden the implementation. Implement the smallest correct slice and leave notes for later milestones.

## Milestone 0 Scope

Implement only the blank kernel/plugin substrate.

Allowed:

- repository scaffold
- Python package and CLI
- local data directory initialization
- SQLite connection and migrations
- event ledger
- brane registry
- relation registry
- settings registry
- secret reference abstraction
- plugin manifest loader
- capability registry
- permission broker
- object store abstraction
- jobs/runs/moves tables and services
- internal event bus
- health/status endpoint
- blank frontend shell only if explicitly requested
- tests

Not allowed in Milestone 0 unless explicitly requested:

- chat UI
- model provider calls
- agents
- memory extraction
- embeddings
- vector search
- Three.js scene
- device mesh
- channel gateways
- robotics connectors
- cloud register
- marketplace

## First Prototype Success Criteria

The first prototype succeeds when this local loop works:

```text
user/system event
→ durable event appended
→ brane or kernel object created
→ plugin/capability boundary respected
→ job/run/move created when needed
→ state is inspectable in SQLite
→ tests pass
```

## Positioning Guidance

Use this current public positioning:

> Your personal AI operating space for agentic, multimodal human-machine collaboration.

Use this thesis when describing branespace:

> Designed for the agentic, multimodal, and embodied AI era, branespace organizes human intent, AI agents, software tools, and physical-world devices into a connected semantic space of persistent objects called branes. Through a new spatial GUI paradigm, it makes conversations, memory, artifacts, agents, and devices visible as part of the same living operating space.

Avoid making the primary tagline about AGI. The architecture may be AGI/post-AGI-aware, but public claims should remain grounded.

## Recommended First Codex Task

If asked to start coding from scratch, implement only:

1. `pyproject.toml`
2. `branespace` package
3. CLI with `branespace init`, `branespace doctor`, and `branespace dev`
4. creation of `~/.branespace` directory layout
5. basic tests

Do not implement frontend, model providers, chat, or 3D scene in the first task.
