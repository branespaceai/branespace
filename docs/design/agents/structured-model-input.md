# Structured Agent model input

Date: 2026-09-30. R&D design and implementation notes; not architecture authority
or release qualification.

## Outcome and scope

The first change preserves Engine-authored instructions separately from selected
context through Core and the model-provider boundary. The model receives the same
authorized context, artifacts and tools. This establishes explicit instruction
semantics; it does not prove better planning or repair the printing scenario.

Three changes have distinct acceptance boundaries: instruction separation,
function-tool support across all four providers, and plugin-owned definitions for
the currently separate computer/image/Web actions. Implement and verify them in
that order; do not disguise all three as a prompt edit.

## First implementation slice

1. Add one closed instruction-aware model contract for text with optional
   artifacts, plus its matching Agent execution profile. Extend the current
   optional-artifact path; preserve the existing response grammar and limits.
   The implemented identity is `model.infer.contextual_tools.v3`; its identities
   and bounds are frozen in the existing ADR-159 companion.
2. Add a narrow optional SDK operation for explicitly selected Engine instructions
   and the existing context layout. Core seals and records their distinct origins
   without persisting raw content. Original handles, ordering, Recall lineage,
   artifact custody, tool exchange and currentness checks remain intact.
3. Split both planning and finalization inputs in the Engine. History, Memory,
   skills, workspace facts and tool evidence stay contextual data. Never infer
   instruction status from text markers, position, or a transient-handle type.
   The trusted installed Engine remains responsible for its authored instruction
   text; this is not containment of malicious plugin code or injection immunity.
4. Provider plugins translate the instruction field into their native instruction
   channel. They retain ownership of wire roles, schemas and result decoding.
   Unsupported exact combinations reject before dispatch; no flattening fallback.
5. Preserve old packages, validators, callbacks, selection facts and saved Profile
   meanings. Explicit Profile replacement selects the new contract and uses the
   existing permission review. Do not copy grants or rewrite active Runs.

Core owns generic validation, provenance and authority. Engine strategy remains
plugin behavior. Tool instructions and implementations remain with their owners.
No new framework, service, process or dependency is required by this proposal.

## Provider scope and subsequent work

| Provider | Current source function-tool support | Status |
| --- | --- | --- |
| OpenAI | Text v1, contextual v1, optional-contextual v2, instruction-aware v3 | First slice implemented in 0.1.35 |
| Ollama | Text v1, contextual v1, instruction-aware v3 | First slice implemented in 0.1.20 |
| Anthropic | No function-tool contract advertised | Explicit function-tool adapter and exact compatibility support |
| Gemini | No function-tool contract advertised | Explicit function-tool adapter and exact compatibility support |

All four remain in scope for completion; current ordinary/structured inference
support is not evidence of function-tool parity. Provider-required continuation
state needs its own bounded custody decision; this first slice does not change
the closed exchange format or claim full reasoning-model support.

After that, expose computer/image/Web through owner-supplied definitions backed by
their existing effect contracts. Model-visible consistency must preserve their
distinct approvals, dispatch and settlement. Host-selected model/resource bindings
must not become model-authored arguments. This later change needs its own bounded
ADR-123/148/159 review; it is not ordinary typed-tool registration.
Remove Engine-specific action grammar
only when the replacement works. Do not create another ambient tool registry or
require local tools to run through MCP. Keep catalog discovery outside each model
round; live invocation authority still requires current checks.

## Acceptance and governing changes

- Verify planning and finalization through the actual Engine, Core callback and
  provider codec with synthetic transport. Assert the captured wire request.
- Adversarial text in user input, history, Memory, skills and results must remain
  context even when it imitates instruction delimiters. Verify exact artifacts,
  tool-call/result pairing, revocation, cancellation and uncertain-outcome behavior.
- Verify unchanged legacy requests and package digests; reject mixed contracts
  before effects. Run focused contract, worker-custody and model-Move tests.
- Then run representative model evaluations separately from codec tests; use a
  simulated printer for the PDF workflow. Live physical effects need their normal
  explicit approval. Record remaining provider/model limitations honestly.

Use a bounded amendment to [ADR-159](../../adr/decisions/agents/ADR-159-profile-bound-agent-tools-and-resilient-invocation-boundary.md)
and its existing companion. Coordinate the exact affected rules in ADR-071,
ADR-081, ADR-123 and ADR-136 and update the decision register before code changes.
No new ADR number or normative companion is needed. Release qualification,
dependency repinning and existing dev-environment recovery are outside this R&D work.

## First-slice verification and activation

Core, Engine 0.3.28, OpenAI 0.1.35 and Ollama 0.1.20 implement the separate
instruction channel. Focused contract, custody, migration, profile, provider and
Shell checks pass. A disposable rehearsal exercised the actual Engine in a clean
worker, Core host callbacks and durable Moves, both providers' native codecs,
an approved synthetic tool, correlated continuation and finalization. Each provider
completed three model calls and one tool call; untrusted markers stayed outside
instructions and durable event content. Model responses and the tool were simulated.
No live model-quality or PDF/printing evaluation ran.

Restart updated Core, replace/activate the Engine and chosen provider release,
and follow the runtime's reconnect or restart instruction. Explicitly select
**Text and files (recommended)** in the Agent profile's conversation-input setting,
save and review permissions. Source-only Core contract stewards need no separate
activation. Existing profiles and onboarding defaults retain their previous mode.

No full suite or qualification ran. Broader checks still expose unrelated
documentation/fixture and test-inventory drift in the existing worktree. The Engine
test directory already exceeds the structural entry limit; this slice adds no entry
there and keeps every changed source file below 1,000 lines. Anthropic/Gemini parity,
native-action definition unification and representative model evaluation remain open.
