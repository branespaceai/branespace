# Scheduled conversation deletion and relational integrity

Status: Owner approved on 2026-10-17, R&D implementation. This design remains
non-authoritative; the bounded amendment to Accepted ADR-172 governs it. It
coordinates permanent conversation deletion with retained scheduling history and
future recurring admission. ADR-175 already requires one selected database,
normalized relationships and fresh-schema correctness across all five adapters.

## Reproduced failure

On Core `c5e1d2662`, the normal application interfaces reproduce this sequence in a
disposable SQLite home with local test providers and no model/network call:

1. Save a scheduled task, claim one due occurrence and submit its ordinary turn.
2. Cancel that queued turn and let the scheduler record `cancelled`.
3. Archive and permanently delete the conversation through its existing owner.
4. Reopen the scheduled-task list.

Deletion succeeds with no pending cleanup. Reopening then raises
`ScheduleConflict: Schedule relation does not match canonical state.` The deletion
owner removes the conversation/turn branes and the relations that touch them,
while the scheduling projection still holds their IDs. Its normal canonical
relation check correctly refuses the incomplete graph.

Exact reproduction command, run from the isolated Core checkout:

```bash
PYTHONPATH=. /Users/ivansivak/dev/projects/branespace/.venv/bin/python -B /private/tmp/brane-schedule-deletion-probe.py
```

The session-local probe and output are retained at
`/private/tmp/brane-schedule-deletion-probe.py` and
`/private/tmp/brane-schedule-deletion-probe.log`. No live home was inspected,
changed, reset or restarted. Schema inspection finds no complete native relationship from occurrence
conversation/turn IDs to their targets. PostgreSQL, Oracle, MySQL and SQL Server
already restrict the schedule's reused conversation through its live brane; SQLite
does not. Neither arrangement permits retained history after ordinary deletion.
Simply adding restrictive live-target FKs would break deletion.

## Approved user-visible behavior

Permanent conversation deletion continues to work after ordinary active-work and
uncertain-attempt checks pass. It removes conversation content and files through
the existing deletion/cleanup owners. Scheduled history remains readable and
shows that its conversation was deleted; it offers no link to a missing target.
The occurrence's terminal outcome is preserved, including `outcome_unknown`.
Deleting a conversation never resubmits an occurrence or authorizes another effect.

A task configured to start each occurrence in a new conversation keeps that
setting and continues normally. If a task is configured to reuse the conversation
being deleted, deletion pauses future admission for that task and records a clear
reason: review the task to start a new conversation. A subsequent explicit save
can establish a new conversation series without changing the saved Profile or
grants. Deletion never silently substitutes a new conversation for reuse.
Already completed, deleted or paused tasks are not reactivated. Historical
occurrences cannot be edited into a different execution outcome.

## Persistence and authority

Use content-free scheduling reference projections for conversation and turn
identities. Every reference resolves through an enforced relationship to either a
live conversation/turn or the existing exact conversation-deletion tombstone.
There is no second database, file ledger or competing durable object identity.
Canonical creation, submission and deletion events remain the authority for the
projection; target existence alone cannot supply permission or prove history.

Live turn references must belong to the same conversation as their occurrence,
using native composite keys. Retired references bind the exact deletion identity
and preserve enough canonical provenance to reject cross-conversation replacement
or forged retirement. Current graph relations and deletion-aware historical
references are validated distinctly; a missing relation alone is never accepted
as proof that the user deleted something.

The selected storage adapter owns the tables, FK/check constraints and projection
writes behind the existing scheduling and conversation-deletion interfaces.
Application services coordinate owners, not SQL. Feature plugins receive no new
storage or deletion authority. Runtime credentials retain their existing scope;
this change adds no online DDL.

Within the existing authorized deletion transaction:

1. Validate exact private ownership, terminal work, retained attempts and the
   current deletion receipt.
2. Record the canonical conversation-deletion fact/tombstone.
3. Retire the affected scheduling references, and pause a task only if its
   currently selected reusable conversation is this target. Record that schedule
   revision through the scheduling owner and its ordinary canonical events.
4. Remove live conversation/turn/content projections through the existing owner.
5. Complete the same idempotent deletion receipt.

Any error rolls the transaction back. An uncertain commit stays uncertain and
uses the existing deletion receipt; it never triggers an automatic re-delete,
re-submit or guessed successful retirement. The complete graph remains valid on
either side of commit. Concurrent occurrence admission and deletion must meet
under the selected database's existing transaction/custody rules; deletion cannot
retire a newly admitted active occurrence.

Rebuild and current-version restore must recover both live and retired targets
from their exact canonical facts. All five fresh schemas implement the same
contract. There is no legacy import, in-place old-home repair or compatibility
fallback.

## Alternatives and tradeoffs

- Restricting deletion while any historical schedule references exist would keep
  FKs intact but leave ordinary conversation deletion unusable indefinitely.
- Cascading away occurrence history would hide execution outcomes and uncertainty.
- Retaining every deleted conversation and turn as a live brane would broaden
  deletion semantics beyond this bounded scheduling correction.
- Silently creating a replacement conversation would alter a reuse task's future
  execution context without review.

The proposed explicit retired references preserve minimal audit identity while
allowing content deletion. Pausing reuse requires one deliberate review before
future runs; tasks that already select a new conversation need no intervention.

## Focused acceptance before integration

Exercise ordinary save/claim/submit/cancel/delete/reopen through real application
interfaces. Repeat for a terminal successful occurrence, a permitted uncertain
outcome, a new-conversation task and a reuse task. Verify an active occurrence
blocks deletion, and deletion/admission races cannot produce an orphan.

On every supported native adapter, directly attempt a nonexistent target,
cross-conversation turn, forged retirement, deletion of a referenced live target
without the owner, and removal of the required tombstone. Check that native
constraints reject them. Inject failures between each transactional step and
verify complete rollback. Repeat deletion with the same receipt, reopen in a new
process, rebuild projections and rehearse current-version restore. No test may
send a model request, use real credentials or touch the developer home.

This correction does not finish schedule-definition/command-field normalization
or standalone skill operation ledgers. Those remain part of the single-database
work before the installation/lifecycle rehearsal and eventual dev cutover.


## Implementation checkpoint — 2026-10-17

ADR-172 and reciprocal ADR-143/173 metadata now record the approved behavior.
The existing deletion transaction pauses affected reuse tasks and retires their
references through the scheduling port before removing live projections. All five
fresh schemas add enforced conversation, turn and deletion relationships. The
Web Shell retains the outcome, shows “Conversation deleted” and removes its dead
conversation link. Explicit save starts a new reuse series; Resume alone refuses
to change its context.

The original SQLite application probe now deletes and reopens successfully. The
seven shared native scenarios cover new/reuse tasks, cancelled and uncertain
outcomes, duplicate receipts, projection rebuild, explicit save, unbound active
custody, concurrency, rollback and invalid native references. The existing local
synthetic-model completion scenario also runs through deletion/rebuild without a
second model invocation on SQLite and PostgreSQL.

Exact focused Python runs use
`/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B`, `PYTHONPATH=.`, and
`-m unittest` in this isolated checkout:

- `tests.integration.agents.pending_inputs.test_scheduled_tasks.SQLiteScheduledDeletionTests`,
  `tests.integration.agents.pending_inputs.test_scheduled_tasks.ScheduledTaskTests`,
  `tests.integration.agents.pending_inputs.test_selected_queue.SQLiteSelectedQueueTests.test_scheduled_dispatch_executes_once_and_is_inspected_over_http`,
  `tests.architecture.conversations.test_accepted_scheduling_adr`, and
  `tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests`
  methods `test_kernel_does_not_import_concrete_layers` and
  `test_data_layer_does_not_import_app_bootstrap_or_surfaces`: 26 passed.
  The completion fixture uses the explicitly supplied disposable plugin checkout
  through `BRANESPACE_TEST_ENGINE_ROOT`. Log:
  `/private/tmp/brane-scheduled-deletion-sqlite-final.log`.
- `tests.integration.agents.pending_inputs.test_scheduled_tasks.PostgreSQLScheduledDeletionTests`
  and `tests.integration.agents.pending_inputs.test_selected_queue.PostgreSQLSelectedQueueTests.test_scheduled_dispatch_executes_once_and_is_inspected_over_http`:
  eight passed against a disposable PostgreSQL container. Log:
  `/private/tmp/brane-scheduled-deletion-pg-final.log`. That run's ninth, native
  restore test failed on the container utility version string; its later exact
  utility run rejected the deliberately unchanged release schema profile.
- `tests.integration.substrate.restore.native.test_record_objects.PostgreSQLScheduledHistoryRestoreTests`:
  one passed through native export, replacement, history publication, reopening
  and rebuilding. Temporary exact catalog/archive profiles came from a separate
  fresh schema. The real verifier still compared the target against those profiles.
  Runner: `/private/tmp/brane-run-schedule-postgresql-restore.py` with
  `/private/tmp/brane-schedule-restore-profile-rehearsal.py`; log:
  `/private/tmp/brane-scheduled-deletion-pg-restore-rd.log`. Checked-in release
  profiles were not changed. This is disposable R&D evidence, not recovery
  qualification.
- `tests.integration.substrate.restore.oracle.test_application_contracts.OracleScheduledDeletionTests`:
  six passed in `/private/tmp/brane-scheduled-deletion-oracle.log`; the subsequently
  added concurrency case passed separately in
  `/private/tmp/brane-scheduled-deletion-oracle-concurrent.log`. Real deletion
  exposed a pre-existing Oracle driver requirement: `executemany` takes a list
  of parameter rows. The native deletion adapter now supplies that list.
- `tests.integration.substrate.restore.mysql.test_application_contracts.MySQLScheduledDeletionTests`:
  seven passed after using the adapter's typed identity/collation expression for
  turn-event lookup. Log: `/private/tmp/brane-scheduled-deletion-mysql-fixed.log`.
  The runner created and removed only its disposable TLS database container.
- `tests.architecture.repository.test_project_metadata.ProjectMetadataTests` methods
  `test_cross_adr_amendments_have_reciprocal_metadata`,
  `test_current_decision_spine_is_the_complete_accepted_corpus`,
  `test_adrs_have_valid_dates_core_sections_and_statuses`, and
  `test_normative_companions_are_exact_single_layer_and_status_bound`: four passed.
  Log: `/private/tmp/brane-scheduled-deletion-adr-structure.log`.

The shared native-reference case was strengthened after review and rerun once
on SQLite, PostgreSQL, Oracle and MySQL. Each rejected direct deletion of a live
referenced target and rejected a retained reference substituted with an existing
but unrelated event. Rollback restored the valid readable history. Logs:
`/private/tmp/brane-scheduled-deletion-canonical-sqlite.log`,
`/private/tmp/brane-scheduled-deletion-canonical-postgresql.log`,
`/private/tmp/brane-scheduled-deletion-canonical-oracle.log`, and
`/private/tmp/brane-scheduled-deletion-canonical-mysql.log`.

From `shell/web`,
`npm run test:interaction -- src/modules/scheduled/SchedulerView.interaction.test.tsx`
passed five cases and `npm run typecheck` passed. Logs:
`/private/tmp/brane-scheduled-deletion-ui.log` and
`/private/tmp/brane-scheduled-deletion-types.log`.

Ruff lint/format checks and Python parsing passed for all 28 affected Python
files. The default structural checker passed 32 of 33 affected parent scopes.
The existing `docs/adr` root mixes the register/historical files and decision
subdirectories at both HEAD and this diff; this change adds no root entry and
does not repair that existing layout violation. No exception was invented.
Full scope: `/private/tmp/brane-scheduled-deletion-structure.json`.

SQL Server has the same implementation and focused test contract but still needs
native execution. The Windows connection is visible; its Mac input control
reported `noWindowsAvailable`, so no remote command was submitted. A complete
fresh-instance integrated rehearsal, final native recovery profiles and release
qualification remain outstanding. The dev home has not been reset or restarted.
