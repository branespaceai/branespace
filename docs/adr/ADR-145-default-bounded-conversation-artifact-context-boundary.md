# ADR-145: Default Bounded Conversation Artifact Context Boundary

Date: 2026-08-26

## Status

Accepted

Accepted on 2026-08-26 after manual Web Shell testing showed that requiring a
user to reselect and reconfirm an artifact produced by the same conversation
made ordinary file revision behave unlike a coherent conversation.

Amended by ADR-147 on 2026-08-27. Artifacts published from a sequential turn's
bounded output workspace follow the same default next-turn context and exact
**Don't use** exclusion behavior.

Amended on 2026-08-27 after manual Web Shell testing showed that a submitted
input remained presented as an unsent composer chip. Completed input artifacts
now follow the same bounded next-turn policy as generated outputs, while the
composer is reserved for newly selected unsent files.

Amended in place on 2026-08-29 after Agentic Engine 0.3.14 retired live
registration of ADR-144's two one-Move `conversation_artifacts` profiles. New
conversation selection and ADR-147 companion-authority revalidation now use
the surviving `conversation_history` model-only and contextual profiles. The
retired identities remain reserved and readable as exact historical durable
facts; they are unavailable to new runtime registration or binding and no
stored identity is rewritten.

Amends: ADR-132, ADR-134, ADR-136, ADR-138, ADR-144

Amended by ADR-159 on 2026-09-06: only the function-tool family combines existing accepted artifact context with exact tools-model scope and context-egress v3; previous artifact selection, exclusion, custody and v2 authority remain unchanged.

## Context

ADR-144 made generated files durable and reusable, but deliberately required
the user to place each exact output version into the next composer and confirm
its recipient again. The resulting flow retained prior text automatically but
excluded the file that the text referred to. A request such as “make the
background black” could therefore reach the model without the PDF being
revised unless the user understood and completed a separate attachment ritual.

The architecture admission gate is met because the change alters persistent
model-egress authority, the meaning of ordinary conversation context, exact
turn input provenance, and Web Shell interaction semantics. It cannot be an
incidental UI clarification of ADR-136 or ADR-144.

## Decision

An ordinary artifact-authoring conversation uses **bounded conversation
context by default**. Earlier completed text remains selected by Core under
ADR-138. The trusted Web Shell additionally projects eligible durable artifact
versions accepted as inputs or published as outputs by earlier completed turns
into the next composition unless the user excludes an exact version for that
turn.

The default artifact candidate policy is deterministic and bounded:

```text
source        = completed turns in the current non-archived conversation
eligibility   = exact accepted input or generated output versions with valid durable metadata
deduplication = exact artifact-version identity
order         = chronological first appearance, then position
limit         = pending newly selected files first, then the newest eligible versions,
                within eight versions and 16 MiB aggregate
exclusion     = exact artifact-version identity for the next accepted turn only
completeness  = incomplete bounded session projection admits no prior file
reinclusion   = only an exact version explicitly excluded in this Shell state
```

The composer displays only newly selected unsent files as pending chips and
clears them after Core accepts the turn. Completed input-attachment and
generated-output cards remain in the transcript and expose **Don’t use in next
prompt**, with an explanation that it omits the exact version from the next
model request but does not delete or detach it from conversation history. An
excluded version may be included again before sending. A successful accepted
submission consumes and resets that disposable exception; browser refresh also
reconstructs the default candidate set from Core. Neither action mutates
durable attachment or artifact history.

Capacity-omitted versions cannot be manually promoted ahead of the deterministic
newest selection. If the bounded Shell read remains incomplete, the newest
eligible versions cannot be proved: the Shell sends no prior conversation file,
keeps newly selected unsent files available, and shows the fail-closed reason.

Core remains the authority for the accepted turn. The Shell submits the exact
bounded artifact/version/content selectors that remain included. Core
revalidates their current graph and object bytes, seals them into the accepted
event, input relations, idempotency digest, and turn projection, and revalidates
model authority before external custody. No browser projection becomes durable
truth and no omitted artifact is silently represented as included.

### Persistent Context Authority Replaces Per-Turn Confirmation

New conversation selection and ADR-147 companion-authority revalidation use
`agent.run.single_move.conversation_history.model_only.v1` or
`agent.run.single_move.conversation_history.contextual.v1`, selected solely by
whether the accepted turn has artifact inputs. Their conversation-context
grant authorizes the profile's bounded earlier completed text and, for the
contextual variant, the exact generated or locally selected artifact bytes
accepted for a turn. The Web Shell does not add a second per-turn recipient
checkbox after that persistent exact-profile grant. Adding a local file is an
explicit composition action; completed input and generated output artifacts
are default candidates for later turns; **Don’t use** is the explicit
per-next-turn exception.

The two ADR-144 identities
`agent.run.single_move.conversation_artifacts.model_only.v1` and
`agent.run.single_move.conversation_artifacts.contextual.v1` are retired from
live registration and binding. They remain reserved in durable schemas and
parsers solely so existing turns and context-selection events retain their
exact historical meaning. Core neither rewrites those facts nor offers either
identity for a newly declared runtime requirement.

The exact `agent.run.conversation_artifacts.v1` steward document and schema
bytes remain unchanged as a historical validation package. In that frozen
document, “the exact admitted profile” describes which profile the package
itself validates; it does not grant current runtime-registration or live-binding
eligibility. Rewording those release-bound bytes would create a different
contract digest without improving historical interpretation. Current live
eligibility is therefore enforced separately by the registration and binding
gates above, while the frozen package continues to validate already-durable
facts under its original exact meaning.

This is a real authority expansion. The context authority scope uses
`agent.run.conversation_context_egress_authority_scope.v2` and includes the
digest of the closed artifact-selection contract in addition to the existing
text-selection contract. An earlier conversation-history grant or the prior
generated-output-only context grant cannot authorize it. The user must make
one explicit decision for the new exact scope. Revocation still removes only
context access and leaves the separate leaf-model grant active. Core
revalidates the exact conjunction at selection and before model custody, so a
concurrent revoke fails closed.

The retained `attachment_egress_confirmed` turn predicate records that the
trusted surface submitted a contextual turn under the active exact context
grant; it no longer denotes a separate checkbox ceremony. It must still match
whether the accepted turn contains artifact inputs. Untrusted callers cannot
obtain egress by asserting the predicate because Core’s model-custody path
independently requires the current scoped grant.

### Bounds And Non-Goals

“Full conversation context” means the complete material admitted by the
published hard bounds, not unbounded transmission. When pending files and
eligible completed versions exceed the limits, pending newly selected files
have priority and the newest eligible completed versions fill the remaining
capacity. The Shell must make the bound visible rather than silently claiming
that every file was sent. Imported files and generated files share the existing
per-file and aggregate contextual byte limits.

This decision does not make artifacts Memory, infer edit lineage, replace an
artifact version in place, transmit archived or deleted sessions, expose host
paths, bypass provider compatibility, weaken immutable plugin releases, or
authorize a model, plugin, or Shell to mutate durable artifact truth directly.

## Alternatives Considered

### Keep The Explicit “Use In Next Prompt” Button

Rejected because it makes the ordinary revision path omit the exact file that
the conversation is about and requires users to understand an implementation
boundary before a natural follow-up works.

### Make Generated Artifacts Part Of Text History

Rejected because role-framed text history and bounded binary artifact inputs
have different validation, provider compatibility, byte, and egress semantics.
They remain distinct inputs within one authorized conversation context.

### Let Core Discover Every Artifact At Dispatch Time

Rejected for this slice because it would make the accepted command’s exact
input depend on later mutable candidate discovery. The trusted Shell proposes
the default set; Core durably seals and revalidates the exact accepted set.

## Consequences

Natural follow-up requests can use or revise a completed input or generated
file without a special reselection or confirmation step. The user sees the
durable file in the transcript and can exclude any exact version from the next
turn. Existing grants require one deliberate reauthorization because their
disclosure meaning was narrower.

The Shell gains a small deterministic default-selection policy and disposable
exclusion state. Core contracts, object materialization, durable input
relations, model-egress checks, and immutable artifact truth remain unchanged.
