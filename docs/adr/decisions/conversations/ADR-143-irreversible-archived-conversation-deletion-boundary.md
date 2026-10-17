# ADR-143: Irreversible Archived Conversation Deletion Boundary

Date: 2026-08-26

## Status

Accepted

Amended by ADR-172 on 2026-10-17: exact content-free deletion facts may validate
retained scheduled occurrence references. The same deletion transaction pauses
current reuse tasks; no content read, restoration, replay or new effect authority
is granted. Existing private scope, receipt and active-work checks remain.

Amended by ADR-173 on 2026-10-05 to retain content-free private deletion authority
after the owned conversation graph is removed, without widening deletion or access.

Amended by ADR-175 on 2026-10-05 for same-deployment restored-history admission:
known later deletions remain excluded; old-history cleanup does not renew itself.

Amended by ADR-144 on 2026-08-26. Permanent conversation deletion removes the
turn-to-generated-artifact grouping relation but does not silently delete the
independent artifact/version/content graph. Artifact deletion requires its own
future explicit authority.

Accepted on 2026-08-26 after the owner required a person to be able to let go
of an archived conversation instead of retaining it forever behind reversible
archive metadata.

Amends: ADR-134, ADR-140

Builds on ADR-001, ADR-002, ADR-065, ADR-088, and ADR-105.

## Context

ADR-134 makes archive reversible and intentionally distinguishes closing a
browser tab from changing durable session state. Its bounded archived-session
inventory originally admitted Restore as its only mutation. That is safe but
incomplete: a local-first product that lets a person accumulate durable
conversations also needs an explicit way to remove a conversation they no
longer want retained in the active Branespace home.

Treating the new control as a presentation-only operation would be dishonest.
The conversation, turns, messages, relations, content objects, events, and
independent Agent Run facts have different ownership and sharing behavior.
Deletion can also be interrupted after database commit but before local object
cleanup. The boundary therefore changes durable lifecycle semantics and passes
the architecture admission gate.

## Decision

Branespace admits one explicit **permanent archived-conversation deletion**
command. It is destructive product deletion from the current Branespace home,
not a claim of forensic erasure.

The command is available only for an exact archived ADR-134 session identity.
The session must have no queued, running, or cancellation-requested turn.
Closing a view remains non-mutating, and Archive remains the ordinary reversible
action. The archived inventory now admits exactly two mutations for an exact
identity: Restore and Delete permanently.

The trusted Shell must present a distinct destructive confirmation before
issuing the command. The confirmation must say that deletion cannot be undone
and must not imply erasure from backups, external providers, shared objects, or
independently owned records. Merely opening or closing the archived inventory
does not disclose transcript content or mutate Core.

Core owns command authority, exact identity, idempotency, and deletion outcome.
One database transaction:

1. appends `kernel.conversation.session.deleted` with bounded identity and
   lifecycle metadata but no prompt or output bytes;
2. removes the session, turn, attachment-selection projection rows;
3. removes the deleted conversation, its turn and message branes, and every
   relation that touches those owned branes; and
4. records each submitted or generated message-content object as a pending
   local cleanup candidate.

The append-only event ledger remains canonical lifecycle evidence. Earlier
events are not rewritten. Independent Job, Run, Move, model-invocation,
capability-invocation, permission, and plugin-lifecycle facts remain because
their truth and audit value are not owned exclusively by the conversation.
Artifact and artifact-version branes, their content, and imported attachments
also remain independently owned.

After commit, Core removes a pending local message-content object only when no
remaining relation, turn, or attachment projection references that exact
content-addressed identity. Shared content therefore survives deletion of one
conversation. Cleanup is retryable from a durable queue and resumes on process
startup. A database-committed deletion with unfinished object cleanup is
reported as deleted with cleanup pending; it is never reclassified as an
undeleted conversation and never recreates removed projections.

Deleting an already deleted session is successful only when the exact completed
idempotency record proves the prior command. An unrelated missing identity is
not found. A reused idempotency key with different intent is rejected. A commit
whose outcome cannot be established remains `outcome_unknown`; clients inspect
the archived inventory before any retry.

For an ADR-173 private conversation, the deletion event retains the principal,
security space and references to the original canonical conversation and ownership
facts. A scope-indexed tombstone projection validates those facts after graph
removal. It is limited to the exact completed prior-command receipt and pending
cleanup; it grants no conversation read, restoration or success for a new key.
User-facing receipt and cleanup requests require current membership and private
scope before receipt, candidate or object access. Service restart may resume only
already-authorized cleanup without a current user login: a bounded scan verifies
each original canonical ownership and deletion fact under current service
namespace admission before selecting any candidate. This grants no content or
audit access. Cleanup uses the selected storage owner's writer exclusion while
checking every remaining object reference. Unresolved managed attempt custody
blocks deletion even when the conversation turn reports `outcome_unknown`;
independent execution and retained-attempt facts remain under their existing owner.
No prompt, output or object bytes enter this retained authority evidence.

ADR-175 restoration captures the complete current deletion tail before replacing
the database. Known deletions newer than the backup remain content-free exclusions
from restored disclosure; generic captain disposition cannot undo permanent
deletion. Missing-tail disaster restoration is outside this initial profile.
Automatic restart cleanup above is limited to the same admitted history. A later
current-history cleanup needs the exact deletion owner's explicit admission,
original provenance, current object-reference checks and unresolved-work fences.
Retaining exclusions imports no bodies and triggers no object deletion by itself.

Conversation deletion advances the ADR-140 conversation-corpus revision and
invalidates disposable semantic-neighborhood projections. A deleted message is
ineligible for future candidate construction. No provider receives a deletion
notification, and no plugin may repair its private index by importing Core
storage or mutating Core projections directly.

### Erasure Stop Line

“Permanently” means that the conversation cannot be restored through this
Branespace home after the command commits. It does not mean secure filesystem
wiping or erasure of:

- append-only lifecycle events and bounded identifiers they already contain;
- independent Agent Run, model, capability, permission, or plugin facts;
- content still referenced by another canonical object;
- imported artifacts or attachments;
- operating-system, filesystem, database, or user-managed backups and snapshots;
- provider-side logs, caches, requests, outputs, or account records; or
- copies previously exported, synchronized, or disclosed outside this home.

Branespace must not claim broader deletion without a later exact owner,
retention, propagation, acknowledgement, failure, and verification contract.

## Alternatives Considered

### Keep archive as the only lifecycle operation

This preserves all evidence but prevents the owner from intentionally reducing
the retained conversation graph in the active home.

### Delete every related event, Run fact, artifact, and byte immediately

Rejected. It breaks append-only canonical truth, may destroy shared or
independently owned facts, cannot be made crash-atomic with filesystem cleanup,
and would make unsupported backup and provider-erasure claims.

### Hide only the archived inventory row

Rejected. That creates a second soft-delete flag while retaining the supposedly
deleted conversation and gives the user a misleading result.

## Consequences

- Archive remains cheap, reversible, and the normal way to remove a session
  from active work.
- Permanent deletion is intentionally harder to reach and confirm.
- The current home no longer projects the deleted conversation, turns, or
  messages, while append-only lifecycle and independent execution facts remain
  inspectable.
- Unshared local message content is eventually removed without risking shared
  content or attachment custody.
- The cleanup queue is a projection and recovery mechanism, not a second
  canonical deletion truth.
- Secure erasure, backup expiry, provider deletion, synchronized propagation,
  retention policy, and bulk deletion remain unadmitted.
