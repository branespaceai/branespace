# AGENTS.md — branespace.ai Repository Instructions

## Scope and Authority

These instructions apply to the whole repository unless a more specific
`AGENTS.md` exists below the file being changed. Follow the user's request,
these instructions, and current Accepted ADRs. Supporting plans, specifications,
audits, release evidence, and historical documents are not architecture
authority.

## Read for the Task

Do not load the documentation corpus indiscriminately. Read according to the
work being done:

1. Inspect the working tree and the source, tests, and configuration directly
   relevant to the task.
2. For product direction, architecture, terminology, or experience design, read
   `docs/vision/VISION.md`. For Web Shell presentation work, also read
   `shell/web/src/brane_uikit/docs/web-shell-ux.md`.
3. Before changing architecture, read `docs/adr/README.md`, then only the
   governing Current Decision Spine anchors, their current amendments or
   supersession metadata, and any exact normative companion required by the
   affected boundary.
4. Read `README.md` only when changing public-facing, user-facing, onboarding,
   or developer-facing documentation and examples.
5. Read `.github/SECURITY.md` when work touches trust boundaries, secrets,
   permissions, external effects, networking, model egress, computer execution,
   snapshots, release evidence, or recovery.

## System Invariants

- **Local-first by default.** User data remains local unless the user explicitly
  enables syncing, sharing, or offloading.
- **Small kernel.** The kernel owns stable abstract primitives, ports,
  registries, policies, state machines, and services. Concrete behavior belongs
  in plugins, projections, adapters, storage backends, channels, surfaces,
  runtimes, or capability providers.
- **Durable events are canonical truth.** Mutable tables, indexes, summaries,
  memories, layouts, embeddings, and views are projections.
- **Everything meaningful is representable as a brane.** Do not create a
  competing durable object universe outside branes, events, and typed
  relations.
- **Capabilities precede actions.** Effects flow through registered capability
  contracts and kernel policy. Capability risk comes from the registered
  contract, never from the caller's requested label.
- **Plugins communicate through kernel contracts.** Use events, branes,
  relations, capabilities, projections, policies, and streams. Do not use
  cross-plugin runtime imports, private service calls, hidden globals, shared
  mutable state, direct table mutation, or concrete-provider dependencies when
  a capability contract is sufficient.
- **First-party features obey plugin boundaries.** Do not move feature behavior
  into Core merely for convenience.
- **Agentic state is explicit and durable.** Jobs, Runs, Moves, plugin lifecycle,
  and permissions use explicit state machines and remain inspectable across UI
  refreshes and process restarts where the governing profile requires it.
- **Operational status is provider-independent.** Under [ADR-167](docs/adr/decisions/substrate/ADR-167-kernel-owned-operational-failures-and-capability-mediated-recovery.md),
  plugins supply typed contract facts; contract owners validate scoped failure
  and recovery evidence; the kernel applies generic identity, revision, and
  lifecycle rules. The status backend and dialog only project that state and
  admitted actions. Never branch on concrete plugin identities or native details
  to clear issues, or replace missing owner recovery reporting with a special
  dismissal. Normal owner workflows publish available recovery proof automatically.
- **Keep entropy near zero.** Implement the smallest correct slice. Do not add a
  speculative abstraction, dependency, service, or boundary for a hypothetical
  future consumer.

## Security and Effect Discipline

- Never bypass the capability registry or policy broker to perform an effect.
- Secrets are references, not settings. Never store credentials as ordinary
  configuration, place them in prompts or evidence, or expose them through
  logs, telemetry, errors, URLs, fixtures, or generated artifacts.
- Require the policy-defined approval for destructive, external, financial,
  privileged, privacy-sensitive, or physical-world effects. Physical actuation
  requires stricter authority than ordinary software automation.
- Treat provider selection and transmission to a model or external service as
  data-egress decisions. Send no unnecessary private data.
- Preserve uncertain external-effect outcomes. Do not silently convert
  `outcome_unknown` into success or failure, and do not automatically retry an
  operation that may already have produced an effect.
- Do not claim sandboxing, containment, cancellation, confidentiality,
  integrity, or recovery guarantees beyond the implemented and documented
  trust model.

## Package Boundaries

```text
branespace/
  app/                 # composition, CLI, process entrypoints, inspection
    services/          # transport-neutral application composition
  bootstrap/           # blank-node startup implementations only
    adapters/
    home/
  surfaces/            # inbound access surfaces
    http/
  kernel/              # domain objects, ports, and use-case services
    domain/
    ports/
    services/
  data_layer/          # persistence adapters only
    common/            # persistence code shared across providers
    mysql/
    oracle/
    postgresql/
    sqlite/
    sqlserver/

plugins/               # repo-local plugin source catalog; not a Python package
shell/                 # human-facing shell source; not durable truth
```

- Bundled SQL, driver imports, migrations, and database routines live under
  `branespace/data_layer`. Under ADR-175, an explicitly admitted startup storage
  provider may own those routines inside its own implementation package. This
  exception does not permit ordinary feature plugins to mutate Core tables or
  move database code into kernel, bootstrap, application services or surfaces.
- `kernel` must not import `branespace.app`, `branespace.bootstrap`,
  `branespace.surfaces`, or `branespace.data_layer`.
- `data_layer` must not import `branespace.app` or `branespace.bootstrap`.
- `bootstrap` may import kernel domain objects and ports, but must not import
  `branespace.app` or `branespace.data_layer`. Bootstrap implementations exist
  only to start a blank local node before plugins are available.
- Provider-specific storage, model, channel, device, robotics, cloud, or
  external-service integrations are plugins, not bootstrap adapters.
- Startup storage providers use ADR-175's independent infrastructure admission;
  database-backed feature activation cannot authorize the adapter needed to open
  that database. SQLite remains bundled/default. Failed selection or unavailable
  remote storage never silently falls back to a new SQLite home.
- `surfaces` contains inbound protocol and UI boundaries. `surfaces/http` may
  import transport-neutral kernel domain objects, ports, service protocols, and
  DTO/schema adapters, but not `branespace.app`, `branespace.bootstrap`,
  `branespace.data_layer`, or feature plugins directly.
- HTTP is an inbound surface, not a generic adapter or a kernel concern.
- `app` is the composition root. `app/services` may compose concrete adapters,
  runtime discovery, transactions, and kernel services into transport-neutral
  operations, but must not own domain rules or format CLI/HTTP responses.
  `app/server` composes server processes.
- Top-level `plugins/` must not contain `plugins/__init__.py`; Branespace source
  must not import `plugins` or `plugins.*`.
- Plugin discovery reads `plugin.json` files as inert data from explicitly
  supplied roots. Discovery must not import runtime modules, infer activation,
  register active providers, grant permissions, execute migrations, or write
  settings.
- Top-level `shell/` is outside the Python package and must not become a source
  of durable truth.

## Implementation Discipline

- Keep the kernel deterministic, explicit, and testable. Prefer small modules
  and boring interfaces over clever abstractions.
- Before adding anything to the kernel, demonstrate why a plugin, projection,
  adapter, capability provider, surface, or test helper is insufficient.
- Require a second concrete consumer before generalizing a reusable kernel
  abstraction unless a security invariant makes earlier generalization
  unavoidable.
- Use Python 3.14, SQLite, Pydantic, `unittest`, and Ruff for current backend
  work. HTTP uses FastAPI or Starlette when needed. Deliberately approved
  frontend work uses TypeScript, SolidJS, Three.js, Web Components, and
  sandboxed iframes for untrusted/generated app surfaces.
- Do not introduce a new framework, service, datastore, queue, or dependency
  without explicit need and justification. In particular, do not introduce
  React, Angular, Redux, Celery, Redis, RabbitMQ, or Temporal unless requested.
- Make the smallest responsible change and preserve unrelated user work in a
  dirty worktree.
- Add focused tests for each meaningful behavior change. Run the relevant tests
  before reporting completion, and report exactly what was and was not run.
- Do not hide an architecture decision inside incidental code. If a choice
  changes durable ownership, authority, trust, canonical truth, persistence, a
  cross-boundary contract, public identity, package boundaries, or state-machine
  semantics, apply the ADR workflow first.
- Keep public claims grounded. Do not add unsupported AGI or security claims.

## R&D and Release-Qualification Workflow

At the start of implementation work, state briefly whether the work is in
**R&D mode** or **release-qualification mode**. Default to R&D mode. A future
release goal does not itself authorize qualification. This workflow applies to
new features, fixes, refactors, and technical investigations.

### R&D mode: fast empirical loop

1. Choose one narrowly scoped capability, behavior, or technical question and
   define its smallest observable end-to-end outcome.
2. Use the closest real interface: build the smallest feature slice, reproduce
   the defect, or state the investigation question or hypothesis.
3. Inspect actual behavior and durable state. Preserve useful failure evidence
   before changing code.
4. Make the smallest responsible change.
5. Rerun the exact scenario and the smallest relevant tests.
6. Add focused regression and adversarial coverage after the behavior is
   understood.
7. Run a complete disposable integrated rehearsal only after the individual
   slices work.

During R&D mode:

- Do not run exhaustive suites after every change.
- Do not repin dependent repositories, rebuild release artifacts, regenerate a
  compatibility lock, or create canonical release evidence.
- Do not use canonical qualification as a debugging loop.
- Prefer feedback measured in seconds or minutes.
- Before starting a command expected to take more than 10 minutes, explain why
  it is necessary, estimate its duration, explain why a cheaper diagnostic is
  insufficient, and obtain the user's explicit approval unless the user already
  requested that exact long-running gate.
- For documentation-only or instruction-only work, validate scope, diff,
  formatting, links or instruction discovery as applicable; do not run product
  suites.

### Entry gate for release qualification

Enter release-qualification mode only when:

- the target behavior passes focused real-interface testing;
- focused regression and architecture checks pass;
- the complete disposable integrated workflow passes;
- for a release task, audit, bundle, and receipt construction have been
  rehearsed with disposable outputs;
- no further source changes are expected; and
- the user explicitly approves qualification after seeing its scope and
  expected duration.

### Release-qualification mode

1. Freeze source coordinates once.
2. Run each exhaustive verifier once.
3. Repin dependent repositories once.
4. Build final artifacts and the compatibility lock once.
5. Run canonical evidence and closeout once.

If qualification reveals a source defect, preserve its failure evidence, exit
qualification, and return to focused R&D. Do not rebuild or repin repeatedly
after incremental fixes. Re-enter qualification only after the disposable
integrated workflow passes again.

## Architecture Decision Workflow

- `docs/adr/README.md` is the sole architecture-decision register and governance
  policy. Confirm an ADR's status and follow current amendment or supersession
  metadata before relying on it.
- Only Accepted ADRs are architecture authority. Proposed ADRs are review
  material and cannot authorize implementation or production eligibility.
- Before creating a numbered ADR, apply every admission-gate question in the
  register. Prefer clarification or a bounded amendment to a new number.
- One ADR records one durable choice and its tradeoffs, not an implementation
  sequence, endpoint, fixture, test matrix, rollout, audit, or release gate.
- Design and feasibility specs, implementation plans, audits, acceptance
  matrices, smoke paths, rollout records, and release evidence are
  non-authoritative.
- Prefer no normative companion. Use at most one exact companion named by an
  Accepted ADR when mechanical schemas, algorithms, limits, or vectors would
  obscure the decision. It introduces no independent choice or companion chain.
- When accepting, amending, superseding, or consolidating an ADR, update the
  Current Decision Spine, reciprocal precedence metadata, any exact companion
  declaration, `LEGACY-MAP.md` where identities retire, executable invariants,
  and ADR structural checks in the same change.
- Resolve removed identities through `docs/adr/LEGACY-MAP.md` and its named
  baseline tag. Never reuse a reserved number, cite a removed ADR as current
  authority, mass-rewrite historical records merely to replace an old path, or
  create redirect stubs, duplicate archive ADRs, symlink forests, or a second
  decision register.

## Completion Standard

Before reporting work complete:

- inspect the final diff for scope, architecture boundaries, accidental files,
  secret exposure, and documentation drift;
- run the smallest verification proportional to the change and record the exact
  commands and outcomes;
- distinguish focused conformance evidence from production or release
  qualification; and
- state any remaining uncertainty, unrun gate, or follow-up plainly.
