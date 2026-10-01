# ADR-166: Contextual Feedback Facts And Provider-Owned Interpretation

Date: 2026-09-10

## Status

Accepted

Accepted on 2026-09-10 after the owner approved shared, Core-backed contextual
assessments with replaceable provider-owned interpretation.

Amended in place on 2026-09-28 on the owner's instruction: the Shell hides
strongly negative related items in their assessed conversation, with an explicit
way to reveal and change that feedback. Provider ranking remains independent.

Amends: ADR-004, ADR-156

Builds on ADR-001, ADR-002, ADR-010, ADR-013, and ADR-150.

## Context

Message particles and plugin-authored record particles need the same durable
user feedback without sharing an interpretation of relevance. Keeping votes in
a ranking provider's index would lose them when that provider is replaced.
Putting the scoring formula in the kernel would impose message semantics on
other brane types. Separate private voting stores would fragment the user's
assessments across providers and data authorities.

## Decision

Core retains contextual assessments as branes and append-only events, with a
rebuildable current-assessment projection. The generic identity is the actor,
context authority and brane, target authority and brane, and assessment kind.
The fact records the target version observed, direction, ordinal strength,
source event, and revision. A replacement changes the current assessment;
withdrawal preserves history and has zero direction and strength. Clicks never
accumulate independent votes for the same identity.

The initial assessment kind is `context_usefulness`. Direction is negative,
neutral, or positive; non-neutral strength is one, two, or three. These are user
choices, not numeric offsets, model labels, or universal confidence. Additional
assessment kinds use the same identity and lifecycle without changing the
meaning of this kind.

Local user feedback stays in the user's local authority even when its target
belongs to another authority. Recording a remote reference does not mirror the
target, disclose feedback to the remote owner, create a remote brane locally,
or authorize a source read. Application surfaces validate the local context and any locally owned target
through their existing source adapters. Other target references record only
the actor's local observation; providers must verify their authority, eligibility
and observed version before using the assessment. Actor identity is
host-derived. Writes use compare-and-set revisions and command identities.
Replay of the same command returns its original result; conflicting reuse and
stale revisions fail without another event.

Kernel types, ports, and services own only this generic fact lifecycle. The
public plugin leaf `branespace.plugin_api.contracts.feedback.assessments_v1`
exposes immutable fact values and validation, never a database or ambient read
authority. A relevance operation may receive an authorized, read-only snapshot
of applicable feedback through its host-bound context. Source authority,
target version, actor, and context remain explicit. Raw private tables are never
shared between plugins.

A provider owns how those facts affect candidates, ranking, and score meaning.
The message provider uses finite standard-deviation adjustments to max cosine,
with its neutral candidate distribution sealed for the query snapshot. The
kernel neither calculates that distribution nor imposes this formula on other
providers. Similarity remains separate from adjusted priority. Eligibility,
archive, deletion, permission, and source-version checks precede interpretation;
positive feedback never restores an ineligible target. Feedback itself grants
no Agent context or external effect.

For related-item presentation, a confirmed current `context_usefulness`
assessment with negative direction and strength three suppresses the exact
target in that conversation by default. This is a reversible Shell visibility
choice, separate from provider scoring and the raw-cosine filter. It neither
deletes a brane nor changes candidate eligibility, rank, Agent context or other
conversations. The Shell applies only feedback bound to the current conversation
identity and target version; a later conversation focus does not undo the choice.
Missing, stale or uncertain feedback is not a hide instruction.
An explicit hidden-items affordance reveals suppressed items with their feedback
controls so the user can change or withdraw the assessment. Weaker feedback,
neutral feedback and withdrawal do not suppress. Acknowledged changes update
visibility immediately, and opening the conversation reads canonical feedback.

## Alternatives

- Provider-private votes couple user facts to a replaceable index and duplicate
  a shared lifecycle.
- A kernel scoring engine couples unrelated ranking spaces and future types.
- Hard exclusion as source policy treats a contextual assessment as permanent
  deletion policy; reversible conversation presentation suppression does not.

## Consequences

The assessment survives provider replacement and can be inspected, revised,
withdrawn, and replayed independently of derived rankings. Its physical Core
storage does not make the kernel aware of message lengths, languages, cosine,
or domain meaning. New providers may consume existing facts using different
formulas; retaining the facts does not promise automatic learning or
generalization to unassessed targets.
