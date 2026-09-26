# ADR Legacy Map

This file resolves architecture decision identities removed from the current
pre-release corpus during the 2026-07-12 baseline consolidation. It also
reserves non-ADR public contract identities when a current Accepted ADR
explicitly retires them. It is a historical index, not a second decision
register and not architecture authority.

Every original file and its exact text is preserved by both:

- annotated tag `adr-baseline-2026-07-12`; and
- commit `86a44c6432199c0c9d1a909e9f02d132ace6ff60`.

The baseline applies to every row below. Removed numbers are permanently
reserved and must never be reused. An `Absorbed` row means that its durable
current rule was restated in the named governing anchor. An `Evidence` row
means that the file recorded rollout, a surface projection, a smoke path, an
audit, or another proof that does not independently govern current architecture.
A `Rejected` row records a proposal that never acquired implementation
authority.

## Absorbed Decisions

| Legacy ID | Original title | Disposition | Current anchor |
| --- | --- | --- | --- |
| ADR-009 | Plugin Manifests Do Not Declare Permission Grants | Absorbed | ADR-010 |
| ADR-011 | Capability Routing Is Separate From Dependency Satisfiability | Absorbed | ADR-028 |
| ADR-014 | Activated Plugin Contracts Are Derived From Activation State | Absorbed | ADR-012 |
| ADR-015 | Active Capability Providers Come From Runtime Provider Descriptors | Absorbed | ADR-016 |
| ADR-017 | Runtime Contributions And App Lifecycle Signals | Absorbed | ADR-016 |
| ADR-018 | App Lifecycle Hook Descriptors Are Runtime Contributions | Absorbed | ADR-016 |
| ADR-019 | App Lifecycle Ready Delivery Boundary | Absorbed | ADR-016 |
| ADR-020 | Plugin Runtime Mount And Start Boundary | Absorbed | ADR-016 |
| ADR-021 | Plugin Runtime Host Context | Absorbed | ADR-016 |
| ADR-024 | CLI Permission Grant Command Boundary | Absorbed | ADR-010 |
| ADR-027 | Capability Permission Decision Inspection | Absorbed | ADR-028 |
| ADR-029 | Capability Request Admission Boundary | Absorbed | ADR-028 |
| ADR-030 | Capability Invocation Preflight Boundary | Absorbed | ADR-028 |
| ADR-031 | Capability Provider Handler Registration Boundary | Absorbed | ADR-016 |
| ADR-032 | Handler-Aware Invocation Preflight Boundary | Absorbed | ADR-028 |
| ADR-033 | Capability Invocation Envelope Boundary | Absorbed | ADR-034 |
| ADR-035 | Durable Capability Invocation Trace Event | Absorbed | ADR-034 |
| ADR-039 | Capability Invocation HTTP Command Boundary | Absorbed | ADR-040 |
| ADR-041 | Local HTTP Capability Invocation Command | Absorbed | ADR-040 |
| ADR-044 | Authenticated Local HTTP Capability Invocation Preflight | Absorbed | ADR-040 |
| ADR-046 | Permission Grant Lifecycle Boundary | Absorbed | ADR-010 |
| ADR-047 | Permission Grant Audit Inspection Boundary | Absorbed | ADR-010 |
| ADR-053 | Permission Prompt And Recovery Boundary | Absorbed | ADR-010 |
| ADR-057 | Trusted CLI Permission Recovery Boundary | Absorbed | ADR-010 |
| ADR-058 | Fixed Local HTTP Permission Recovery Command Boundary | Absorbed | ADR-040 |
| ADR-063 | Inter-Plugin Composition Membrane Boundary | Absorbed | ADR-004 |
| ADR-066 | Core Artifacts Source Contract Name Boundary | Absorbed | ADR-065 |
| ADR-067 | Artifact Content Reference And Version Boundary | Absorbed | ADR-065 |
| ADR-068 | Artifact Identity And Materiality Contract Boundary | Absorbed | ADR-065 |
| ADR-069 | Artifact Version Ownership Relation Boundary | Absorbed | ADR-065 |
| ADR-072 | Provider Metadata Facet Boundary | Absorbed | ADR-071 |
| ADR-073 | Model Inference Invocation Contract Boundary | Absorbed | ADR-071 |
| ADR-075 | Durable Local Connection Lifecycle Boundary | Absorbed | ADR-074 |
| ADR-076 | First Vault Backends And Combined Onboarding Boundary | Absorbed | ADR-074 |
| ADR-077 | Trusted Local HTTP Connection Onboarding Boundary | Absorbed | ADR-074 |
| ADR-078 | Operation-Scoped Runtime Connection Secret Resolution Boundary | Absorbed | ADR-074 |
| ADR-080 | Durable Model Invocation Facts Boundary | Absorbed | ADR-079 |
| ADR-082 | Trusted Local Model Invocation Boundary | Absorbed | ADR-071 |
| ADR-083 | Trusted Local Model Authority Command Boundary | Absorbed | ADR-079 |
| ADR-084 | Local Model Caller Plugin Boundary | Absorbed | ADR-016 |
| ADR-086 | Ollama Local Provider Runtime Boundary | Absorbed | ADR-081 |
| ADR-089 | Message Content Object Envelope Boundary | Absorbed | ADR-088 |
| ADR-091 | Trusted Local Conversation Append And Window Boundary | Absorbed | ADR-088 |
| ADR-092 | Trusted Local Conversation Model Turn Boundary | Absorbed | ADR-095 |
| ADR-093 | Trusted Local Conversation Model Turn Provenance Inspection Boundary | Absorbed | ADR-105 |
| ADR-094 | Local Main Conversation And Latest Window Boundary | Absorbed | ADR-088 |
| ADR-096 | Bounded Conversation Context Composition Boundary | Absorbed | ADR-095 |
| ADR-098 | Conversation Context Assembly Boundary | Absorbed | ADR-095 |
| ADR-099 | Context Assembly Source Contract Boundary | Absorbed | ADR-095 |
| ADR-100 | Context Assembly Source Stewardship Plugin Boundary | Absorbed | ADR-095 |
| ADR-101 | Context Assembly Binding Profile Boundary | Absorbed | ADR-097 |
| ADR-102 | Trusted Local Context-Bound Conversation Model Turn Boundary | Absorbed | ADR-095 and ADR-105 |
| ADR-104 | Message Authorship Source Contract Boundary | Absorbed | ADR-103 |
| ADR-106 | Trusted Local Capability Result Message Recording Boundary | Absorbed | ADR-105 |
| ADR-107 | Trusted Local Turn-Step Coordinator Boundary | Absorbed | ADR-105 |
| ADR-108 | Model Invocation Capability Request Causality Boundary | Absorbed | ADR-105 |
| ADR-109 | Trusted Local Model Capability Request Causality Recording Boundary | Absorbed | ADR-105 |
| ADR-110 | Model Capability Request Causality Inspection Boundary | Absorbed | ADR-105 |
| ADR-111 | Trusted Local Turn-Step Chain Inspection Boundary | Absorbed | ADR-105 |
| ADR-112 | Downstream Provider Binding Plan Boundary | Absorbed | ADR-115 |
| ADR-113 | Host-Mediated Delegated Model Inference Invocation Boundary | Absorbed | ADR-115 |
| ADR-114 | Host-Mediated Delegated Model Inference Runtime Slice | Absorbed | ADR-115 |

For ADR-098 and ADR-099, `Absorbed` applies only to the durable current rules:
context composition is plugin-owned, explicit, policy-gated, and
operation-bound. Their unimplemented static `context.*` role identities were
deliberately retired by ADR-095 and are not current contract identities.

## Historical Evidence

| Legacy ID | Original title | Disposition | Current anchor |
| --- | --- | --- | --- |
| ADR-022 | First System Runtime Probe Plugin | Evidence | ADR-016 |
| ADR-025 | First System Provider Probe Plugin | Evidence | ADR-016 |
| ADR-026 | First System Caller Probe Plugin | Evidence | ADR-016 |
| ADR-036 | Capability Invocation Trace Inspection Boundary | Evidence | ADR-034 |
| ADR-037 | Capability Invocation Trace HTTP Inspection Boundary | Evidence | ADR-034 |
| ADR-038 | Capability Invocation Preflight HTTP Inspection Boundary | Evidence | ADR-028 |
| ADR-043 | Web Shell Capability Invocation Dogfood Boundary | Evidence | ADR-040 |
| ADR-045 | First Permission-Gated Capability Dogfood Boundary | Evidence | ADR-010 |
| ADR-048 | Permission Audit HTTP Read Boundary | Evidence | ADR-010 |
| ADR-049 | Permission Audit Web Shell Read Boundary | Evidence | ADR-010 |
| ADR-050 | Capability Permission Decision HTTP Read Boundary | Evidence | ADR-028 |
| ADR-051 | Permission Decision Web Shell Read Boundary | Evidence | ADR-028 |
| ADR-052 | Capability Preflight Web Shell Diagnostics Boundary | Evidence | ADR-028 |
| ADR-054 | Permission Promptability Read Projection Boundary | Evidence | ADR-010 |
| ADR-055 | Permission Promptability Local HTTP Read Boundary | Evidence | ADR-010 |
| ADR-056 | Permission Promptability Web Shell Read Boundary | Evidence | ADR-010 |
| ADR-059 | Web Shell Fixed Permission Recovery Control Boundary | Evidence | ADR-040 |
| ADR-060 | Temporary Web Shell Interaction Verification Boundary | Evidence | ADR-040 |
| ADR-061 | Permission Promptability And Recovery Dogfood Boundary Audit | Evidence | ADR-010 |
| ADR-062 | Milestone 1 Core Plugin Dogfood Entry Boundary | Evidence | ADR-004 |
| ADR-070 | Core Artifacts Source Contract Boundary Audit | Evidence | ADR-065 |
| ADR-085 | Trusted Local OpenAI Smoke Path Boundary | Evidence | ADR-081 |
| ADR-087 | Trusted Local Ollama Manual Smoke Path Boundary | Evidence | ADR-081 |
| ADR-090 | Trusted Local Conversation Read Query Boundary | Evidence | ADR-088 |

## Rejected Proposal

| Legacy ID | Original title | Disposition | Current anchor |
| --- | --- | --- | --- |
| ADR-119 | Exact Operation Connection Binding And Agent Role Deferral Boundary | Rejected | None |

## Retired Runtime And Preset Identities

These rows reserve exact public identities only. The named current Accepted ADR
remains the sole authority for their disposition and historical-readback rules.
They must never be reused for a new contract or semantic meaning.

| Exact identity | Disposition | Current anchor |
| --- | --- | --- |
| `agent.run.single_move.conversation_artifacts.model_only.v1` | Reserved historical profile | ADR-145 |
| `agent.run.single_move.conversation_artifacts.contextual.v1` | Reserved historical profile | ADR-145 |
| `agent.run.sequential.conversation_trusted_host.v1` | Reserved historical contract/execution profile | ADR-148 |
| `agent.run.sequential.conversation_contextual_trusted_host.v1` | Reserved historical contract/execution profile | ADR-148 |
| `agent.run.semantics.sequential.conversation_trusted_host.v1` | Reserved historical semantic profile | ADR-148 |
| `agent.run.semantics.sequential.conversation_contextual_trusted_host.v1` | Reserved historical semantic profile | ADR-148 |
| `agent.run.request.sequential_conversation.v1` | Reserved historical request schema | ADR-148 |
| `agent.run.request.sequential_conversation_contextual.v1` | Reserved historical request schema | ADR-148 |
| `agent.run.sequential.conversation_tools_trusted_host.v2` | Reserved historical contract/execution profile | ADR-148 |
| `agent.run.sequential.conversation_contextual_tools_trusted_host.v2` | Reserved historical contract/execution profile | ADR-148 |
| `agent.run.sequential.conversation_tools_trusted_host.v3` | Reserved historical contract/execution profile | ADR-148 |
| `agent.run.sequential.conversation_contextual_tools_trusted_host.v3` | Reserved historical contract/execution profile | ADR-148 |
| `agent.run.semantics.sequential.conversation_tools_trusted_host.v2` | Reserved historical semantic profile | ADR-148 |
| `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v2` | Reserved historical semantic profile | ADR-148 |
| `agent.run.semantics.sequential.conversation_tools_trusted_host.v3` | Reserved historical semantic profile | ADR-148 |
| `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v3` | Reserved historical semantic profile | ADR-148 |
| `agent.run.sequential.conversation_contextual_tools_trusted_host.v4` | Reserved historical contract/execution profile | ADR-148 |
| `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v4` | Reserved historical semantic profile | ADR-148 |
| `agent.run.request.sequential_conversation_contextual.v2` | Reserved historical request schema | ADR-148 |
| `agent.run.composition_preset.sequential_trusted_host.v2` | Reserved historical preset family | ADR-148 |
| `agent.run.composition_preset.sequential_trusted_host.v3` | Reserved historical preset family | ADR-148 |
| `agent.run.composition_preset.sequential_trusted_host.v4` | Reserved legacy preset family with only ADR-163's closed migration and nonterminal-turn compatibility | ADR-163 |

## Numbering

The current corpus and this map form one identity namespace. The next eligible
number is `171`. A later consolidation may add entries, but it must never
remove a reservation or assign an existing current or legacy number again.
