# Web Shell R&D hinge decisions

Status: non-authoritative feasibility and decision memo. This document is not
an Accepted ADR and authorizes no boundary change.

Date: 2026-08-19

Candidate branch: `codex/production-spatial-web-shell`

## Implemented boundary before the hinges

The candidate already has a pre-render dual-handoff bootstrap, closure-owned
trusted operations, a bounded bundled-module/view host, a host-owned System
surface, real plugin-settings compare-and-swap, read-only contract-profile
inspection, a Core-backed model-only Agentic journey, and a lazy
authority-free spatial fallback. Core remains the only source of lifecycle,
provider, permission, Job/Run/Move, event, trace, and settings truth.

The remaining choices below must not be inferred from that implementation.

## Hinge 1: Web plugin lifecycle mutation

### Evidence

Core implements `kernel.plugins.install`, `kernel.plugins.enable`,
`kernel.plugins.disable`, and `kernel.plugins.activate` in
`branespace/app/services/plugin_management/lifecycle/commands.py`. Their policy
admits `local.cli` only. There are no corresponding HTTP routes. The existing
Web routes expose authoritative catalog, preflight, activation, contract, and
runtime projections but cannot mutate lifecycle.

Installing or activating a discovered plugin changes durable lifecycle and can
make trusted same-user plugin code eligible to execute. A browser toggle is
therefore not an innocent presentation preference.

### ADR admission gate

1. Concrete pressure: yes; the System GUI request asks for plugin management.
2. Durability: yes; this changes authority, a public HTTP boundary, durable
   lifecycle state, and code-execution eligibility.
3. Alternatives: yes; retain CLI-only mutation, admit closed Web mutations, or
   defer the whole manager.
4. Novelty: likely a bounded cross-ADR amendment rather than an unrelated new
   architecture family. ADR-008/ADR-012 own lifecycle meaning and ADR-040 owns
   authenticated local HTTP mutation.
5. Stability: yes if the decision is restricted to source-discovered exact
   plugin identities and the four existing lifecycle commands, independent of
   one plugin fixture.
6. Ownership: known; application lifecycle services remain authoritative,
   typed adapters belong in `surfaces/http`, and trusted Shell operations retain
   the bearer.

### Options

- Keep lifecycle mutation CLI-only. The System surface remains a truthful
  lifecycle/preflight/runtime inspector plus settings editor.
- Admit four dedicated authenticated HTTP commands for exact discovered plugin
  identities. Each route would define closed request/response DTOs, exact
  idempotency and uncertain-outcome behavior, no remote package acquisition,
  no generic plugin dispatcher, no browser-owned lifecycle truth, and
  host-owned confirmation appropriate to the risk.
- Admit only a smaller subset. This creates partial lifecycle UX and still
  needs an explicit rule for which transitions receive Web authority.

Recommendation: if mutation is required for this milestone, admit the four
existing lifecycle commands as one closed local-Shell amendment. Exclude
runtime load/reload, marketplace acquisition, arbitrary paths/URLs, and generic
settings actions. Do not implement buttons before that amendment is accepted.

## Hinge 2: profile management

### Evidence

ADR-097 states that profile storage and precedence are contract-specific and
accepts no universal profile table, profile Brane, settings key, or global
precedence lattice. Current HTTP catalogs expose semantic `profile_id` values;
those are contract identities, not user-saved configurations. Core exposes no
universal profile CRUD service or route.

### ADR admission gate

1. Concrete pressure: partially yes; the product request names profiles, but
   no concrete profile family or consumer has been selected.
2. Durability: yes; saved profiles introduce ownership, persistence, identity,
   migration, and precedence.
3. Alternatives: yes; read-only contract identities, one contract-specific
   saved preset, or a forbidden universal store.
4. Novelty: unknown until the concrete contract is named. ADR-097 deliberately
   requires contract-specific ownership.
5. Stability: unknown without the selected scope and precedence rule.
6. Ownership: unknown without the contract steward and consuming operations.

The gate therefore does not currently admit an ADR or implementation. Creating
a generic Shell profile database would make uncertainty look settled and would
contradict ADR-097.

### Options requiring product direction

- Keep the current read-only contract-profile inventory for this milestone.
- Choose Agentic model-only composition presets as the first concrete family.
  A follow-up design must define durable identity, exact agent/model/provider
  coordinates, availability drift, precedence versus per-operation overrides,
  ownership, migration, and typed HTTP commands.
- Choose another already bounded contract-specific family and name its steward
  and consuming operation. Connection records should remain connections rather
  than being relabeled as universal profiles.

Recommendation: choose one concrete Agentic composition-preset consumer if
saved profiles are essential. Do not generalize it into a universal profile
manager.

## Hinge 3: production Shell artifact ownership and serving

### Evidence

ADR-006 fixes source ownership at `shell/web` and permits production builds to
be packaged as application assets, but does not select a release coordinate or
server. The frozen `0.1.0rc1` Web Shell integration contract describes a
separate Shell server that proxies relative `/api` requests and explicitly
excludes the Shell from the Core artifact. That release contract is evidence,
not architecture authority.

The current Vite build is deterministic and content-hashed, but Vite serving
cannot be the ordinary-user topology. No accepted decision owns an embedded
asset root, separately pinned Shell artifact, static caching policy, SPA
fallback, or compatibility coordinate.

### ADR admission gate

1. Concrete pressure: yes; ordinary users must run the candidate without Node
   or Vite.
2. Durability: yes; this chooses package/release ownership, process topology,
   trust, caching, and compatibility identity.
3. Alternatives: yes; a separately pinned Shell artifact/server, a Core-
   embedded exact asset tree, or continued R&D deferral.
4. Novelty: yes. No Accepted ADR chooses between the viable alternatives.
5. Stability: yes; the choice is independent of the current Agentic or spatial
   implementation.
6. Ownership: known enough to decide: ADR-006 owns Shell source, ADR-005 owns
   HTTP package placement, ADR-040/ADR-042 own command/launch authority, and a
   versioned integration contract owns compatibility claims.

### Options

- Separately pinned Shell artifact served by a dedicated local Shell server
  with a same-origin `/api` proxy. This aligns with the frozen v1 integration
  contract but adds a release coordinate and coordinated local server process.
- Exact Shell asset tree embedded in the Core artifact and served on Core's
  loopback origin. This is operationally smaller for users but changes the v1
  topology and Core artifact contents, so it requires an explicitly versioned
  contract and deliberate cache/asset-root boundary.
- Defer. This leaves the R&D candidate dependent on Vite and cannot satisfy the
  production milestone.

Recommendation: prefer the separately pinned artifact/server because it
preserves the existing v1 contract and keeps Shell release identity explicit.
Choose embedding only if the one-process ordinary-user experience is worth a
new versioned integration contract and broader Core artifact responsibility.

## Non-architecture execution blocks in this environment

Two required R&D gates could not run because the environment's automatic
approval allowance was exhausted:

- downloading pinned `three` and `@types/three` packages for the WebGPU
  renderer;
- binding the local Vite/Core loopback servers for actual-browser rehearsal.

No workaround, donor dependency copy, generated artifact copy, or false browser
claim was used. Explicit user authorization is required before retrying those
operations, and the WebGPU/browser gates remain unrun until they succeed.
