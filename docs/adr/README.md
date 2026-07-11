# Architecture Decision Register

This directory is the authoritative architecture decision corpus for
branespace. ADR numbers preserve decision history; a later ADR may amend or
supersede an earlier one without rewriting the earlier decision as if it never
existed.

## Reading Rules

1. Read the ADR's `Status` section first.
2. Follow every explicit `Amended by`, `Extended by`, or `Superseded by`
   reference before treating older prose as current policy.
3. A historical implementation description is evidence of what a slice proved,
   not permission to bypass a later activation gate.
4. `Proposed` ADRs are not implementation authority.
5. Cross-repository tests prove compatibility only; they cannot accept a Core
   architecture decision.

## Current Decision Spine

The most consequential current chains are:

```text
kernel and persistence
ADR-001 -> ADR-005

plugin lifecycle and runtime
ADR-007 -> ADR-008 -> ADR-016 -> ADR-023 -> ADR-063 -> ADR-097 -> ADR-117
        -> ADR-118

HTTP command authority
ADR-038 -> ADR-041 -> ADR-044 -> ADR-077

model inference
ADR-071 -> ADR-073 -> ADR-078 -> ADR-079 -> ADR-080 -> ADR-081
        -> ADR-112 -> ADR-113 -> ADR-114 -> ADR-115 -> ADR-117 -> ADR-118

agent runtime
ADR-115 -> ADR-116 -> ADR-117 -> ADR-118

conversation substrate
ADR-083 -> ADR-091 -> ADR-095 -> ADR-096 -> ADR-102 -> ADR-111
```

ADR-115 is authoritative for the current separation between bounded composite
model providers and durable agent runtimes. In particular, Jobs/Runs/Moves and
agentic orchestration do not belong inside `model.infer`.

ADR-116 is authoritative for the first accepted bounded `agent.run` profile
and for the permanent separation between kernel-owned typed role contracts and
plugin-owned agent, memory, tool, and computer-resource implementations. Its
exact single-Move cardinality is a conformance proof, not the general runtime
architecture: future engine plugins own dynamic continuation and termination
inside host-bound roles, policy, budgets, lifecycle, and provenance.
The exact-revision external production gate is closed at agentic-engine commit
`a6c2c596e9857c272990d7e3569cc16b86909e1f`; that eligibility applies only to
the unchanged single-Move profile.

ADR-117 is authoritative for inert, versioned source capability-contract
packages and exact provided/required compatibility references. These source
claims do not establish runtime provider conformance, trust, selection,
activation, authority, or invocation eligibility. ADR-117 also amends the
durable plugin lifecycle so installing a changed release identity replaces its
metadata atomically and resets it to `installed`; explicit enablement,
activation, and any required reauthorization still follow.

ADR-118 is authoritative for manifest-declared runtime artifact sets,
host-derived activated artifact revisions, verified-byte Python module loading,
and provider-scoped contract sidecars. Sidecars are runtime identity claims,
not semantic proof, authority, routing, or binding. Runtime inspection bounds
the new identity collections and exposes omitted counts. The existing
`agent.run.binding.v1` schema remains unchanged.

## Consistency Audits

The 2026-07-10 full-corpus cross-check is recorded at
`docs/superpowers/specs/2026-07-10-adr-consistency-audit.md`. It records
validated contradictions, their disposition, and remaining deferred design
work. Future audits should update that report or add a dated successor rather
than creating an ADR merely to say that an audit occurred.

The corrected non-normative direction from that proof toward a general dynamic
agent runtime is recorded at
`docs/superpowers/specs/2026-07-11-dynamic-agent-run-session-feasibility.md`.

## Maintenance

When accepting a decision that changes existing semantics:

- add the new ADR only when it establishes a durable decision that cannot be
  expressed as a clarification;
- add explicit amendment metadata to every affected older ADR;
- keep historical rollout text, but label it historical where necessary;
- update this decision spine when the governing path changes;
- include tests for executable invariants and do not use prose to excuse a
  fail-open implementation.
