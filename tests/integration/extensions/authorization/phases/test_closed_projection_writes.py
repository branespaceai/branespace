"""Closed refresh commands persist final projections without losing canonical facts."""

import unittest
from collections import Counter
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle.refresh import (
    OAuthRefreshUnavailable,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands import (
    completion_write,
    fixed_writes,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    ProjectionAccess,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.owner import (
    CurrentCeremonyProjection,
)
from branespace.data_layer.common.authorization_journal.phase.closed import closed_phase
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as scenario
from tests.integration.extensions.authorization.lifecycle import test_refresh as fixture


class _InterruptedCommand(BaseException):
    pass


class ClosedProjectionWriteTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = fixture.OAuthRefreshTests.initial
    refresh = fixture.OAuthRefreshTests.refresh

    def durable_counts(self):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            return {
                table: connection.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                for table in ("events", "branes", "relations", *schema.COLUMNS)
            }

    def test_refresh_flushes_one_final_projection_per_durable_command(self):
        previous, vault = self.initial()
        before = self.durable_counts()
        flushes, changed = [], Counter()
        persist = CurrentCeremonyProjection._persist

        def observe(owner, old, new):
            self.assertTrue(closed_phase(owner._observed_phase))
            self.assertEqual(owner._depth, 1)
            self.assertEqual(len(new[schema.HEAD]), 1)
            self.assertEqual(next(iter(new[schema.HEAD].values()))["complete"], 1)
            changes = Counter(
                {
                    table: sum(old[table].get(key) != row for key, row in rows.items())
                    for table, rows in new.items()
                }
            )
            changed.update(changes)
            flushes.append(changes)
            return persist(owner, old, new)

        with (
            patch.object(CurrentCeremonyProjection, "_persist", observe),
            self.network(
                (
                    {
                        "access_token": "disposable.coalescing.fixture",
                        "token_type": "Bearer",
                        "expires_in": 110,
                    },
                )
            ),
        ):
            current = self.refresh(previous, vault)

        self.assert_durable_current(current)
        after = self.durable_counts()
        self.assertEqual(after["events"] - before["events"], 14)
        self.assertEqual(after["branes"] - before["branes"], 3)
        self.assertEqual(after["relations"] - before["relations"], 2)
        self.assertEqual(len(flushes), 5)
        self.assertTrue(all(item[schema.HEAD] == 1 for item in flushes))
        self.assertEqual(changed[schema.OPERATION], 2)
        self.assertEqual(changed[schema.EFFECT], 3)
        # Publication retires the prior custody and publishes the successor.
        self.assertEqual(changed[schema.CUSTODY], 4)
        self.assertEqual(changed[schema.VALIDATION], 1)
        self.assertEqual(
            current.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1
        )

    def test_final_flush_failure_rolls_back_events_graph_and_private_state(self):
        previous, vault = self.initial()
        before, audited = self.durable_counts(), self.inspect()
        owners = []

        def interrupt(owner, old, new):
            self.assertTrue(closed_phase(owner._observed_phase))
            self.assertEqual(owner._depth, 1)
            owners.append(owner)
            raise _InterruptedCommand

        with (
            patch.object(CurrentCeremonyProjection, "_persist", interrupt),
            patch.object(OAuthCredentialVault, "read_candidate") as vault_read,
            self.assertRaises(_InterruptedCommand),
        ):
            self.refresh(previous, vault)
        vault_read.assert_not_called()
        self.assertEqual(len(owners), 1)
        self.assertEqual(owners[0]._entries, {})
        self.assertIsNone(owners[0]._scope)
        self.assertIsNone(owners[0]._observed_phase)
        self.assertEqual(self.durable_counts(), before)
        self.assertEqual(self.inspect(), audited)

    def test_final_flush_compares_original_complete_predecessor(self):
        previous, vault = self.initial()
        before, audited = self.durable_counts(), self.inspect()
        persist = CurrentCeremonyProjection._persist
        altered = []

        def change_predecessor(owner, old, new):
            self.assertTrue(closed_phase(owner._observed_phase))
            self.assertEqual(next(iter(old[schema.HEAD].values()))["complete"], 1)
            owner._journal._db.execute("UPDATE oauth_ceremony_heads SET complete=0")
            altered.append(True)
            return persist(owner, old, new)

        with (
            patch.object(CurrentCeremonyProjection, "_persist", change_predecessor),
            patch.object(OAuthCredentialVault, "read_candidate") as vault_read,
            self.assertRaises(
                (
                    AuthorizationCeremonyConflict,
                    AuthorizationCeremonyUnavailable,
                    OAuthRefreshUnavailable,
                )
            ),
        ):
            self.refresh(previous, vault)
        vault_read.assert_not_called()
        self.assertEqual(altered, [True])
        self.assertEqual(self.durable_counts(), before)
        self.assertEqual(self.inspect(), audited)

    def test_fixed_commands_map_returned_events_by_identity_not_result_order(self):
        previous, vault = self.initial()
        read = ProjectionAccess.read
        returned = []

        def reverse_returned_events(access, statement, parameters, maximum_rows, **options):
            rows = read(access, statement, parameters, maximum_rows, **options)
            if statement.startswith("INSERT INTO events"):
                self.assertIn(maximum_rows, (2, 5))
                self.assertEqual(len(rows), maximum_rows)
                returned.append(rows)
                return rows[::-1]
            return rows

        with (
            patch.object(ProjectionAccess, "read", reverse_returned_events),
            self.network(
                (
                    dict(
                        access_token="disposable.reordered.fixture",
                        token_type="Bearer",
                        expires_in=110,
                    ),
                )
            ),
        ):
            current = self.refresh(previous, vault)
        self.assertEqual([len(rows) for rows in returned], [5, 2, 5])
        self.assert_durable_current(current)

    def test_unordered_native_sequences_fail_before_projection_or_vault_access(self):
        previous, vault = self.initial()
        before, audited = self.durable_counts(), self.inspect()
        read = ProjectionAccess.read
        altered = []

        def corrupt_returned_sequence(access, statement, parameters, maximum_rows, **options):
            rows = read(access, statement, parameters, maximum_rows, **options)
            if statement.startswith("INSERT INTO events"):
                rows = tuple(dict(row) for row in rows)
                rows[1]["sequence"] = rows[0]["sequence"]
                altered.append(True)
            return rows

        with (
            patch.object(ProjectionAccess, "read", corrupt_returned_sequence),
            patch.object(OAuthCredentialVault, "read_candidate") as vault_read,
            self.assertRaises((AuthorizationCeremonyUnavailable, OAuthRefreshUnavailable)),
        ):
            self.refresh(previous, vault)
        vault_read.assert_not_called()
        self.assertEqual(altered, [True])
        self.assertEqual(self.durable_counts(), before)
        self.assertEqual(self.inspect(), audited)

    def test_partial_graph_set_write_rolls_back_canonical_events(self):
        previous, vault = self.initial()
        before, audited = self.durable_counts(), self.inspect()
        insert = fixed_writes._insert_rows
        interrupted = []

        def interrupt_after_branes(owner, table, columns, values):
            insert(owner, table, columns, values)
            if table == "branes":
                self.assertEqual(len(values), 3)
                interrupted.append(True)
                raise _InterruptedCommand

        with (
            patch.object(fixed_writes, "_insert_rows", interrupt_after_branes),
            patch.object(OAuthCredentialVault, "read_candidate") as vault_read,
            self.assertRaises(_InterruptedCommand),
        ):
            self.refresh(previous, vault)
        vault_read.assert_not_called()
        self.assertEqual(interrupted, [True])
        self.assertEqual(self.durable_counts(), before)
        self.assertEqual(self.inspect(), audited)

    def test_fixed_fragment_failure_cannot_be_caught_then_committed(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.data_layer.common.authorization_journal.phase import closed
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        previous, vault = self.initial()
        before, audited = self.durable_counts(), self.inspect()
        insert, execute, caught = fixed_writes._insert_rows, closed._execute, []

        def interrupt(owner, table, columns, values):
            insert(owner, table, columns, values)
            if table == "branes":
                raise _InterruptedCommand

        def swallow(request, participants, observed):
            try:
                return execute(request, participants, observed)
            except _InterruptedCommand:
                caught.append(participants.phase._command_failed)
                return closed.RefreshTransitionResult(None, participants.before)

        with (
            patch.object(
                refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
            ),
            patch.object(fixed_writes, "_insert_rows", interrupt),
            patch.object(closed, "_execute", swallow),
            self.assertRaises((TransactionScopeError, OAuthRefreshUnavailable)),
        ):
            self.refresh(previous, vault)
        self.assertEqual(caught, [True])
        self.assertEqual(self.durable_counts(), before)
        self.assertEqual(self.inspect(), audited)

    def test_candidate_batch_failure_keeps_prior_trace_and_no_validation(self):
        previous, vault = self.initial()
        before = self.durable_counts()
        append = fixed_writes._append_events
        interrupted = []

        def interrupt_candidate(owner, values):
            events = append(owner, values)
            if len(values) == 2:
                self.assertEqual(len(events), 2)
                interrupted.append(True)
                raise _InterruptedCommand
            return events

        with (
            patch.object(fixed_writes, "_append_events", interrupt_candidate),
            self.network(
                (
                    dict(
                        access_token="disposable.candidate.rollback",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
            self.assertRaises(_InterruptedCommand),
        ):
            self.refresh(previous, vault)
        current = self.inspect()
        self.assertEqual(interrupted, [True])
        self.assertEqual(self.durable_counts()["events"] - before["events"], 7)
        self.assertEqual(current.pointer, previous.pointer)
        self.assertEqual(current.lifecycle.state, "refreshing")
        self.assertEqual(current.custody[-1].state.status, "reserved")
        self.assertEqual(current.validations, previous.validations)
        self.assertEqual(current.effects[-1].state.stage, "traced")

    def test_publication_pair_cas_rejects_one_changed_predecessor_atomically(self):
        previous, vault = self.initial()
        before = self.durable_counts()
        update = completion_write.update_publication_custody
        conflicts = []

        def change_one_predecessor(owner, changes):
            old = next(old for old, _ in changes if old["status"] == "current")
            owner._write(
                "UPDATE oauth_ceremony_custody SET state_revision=state_revision+1 "
                "WHERE custody_id=:id",
                {"id": old["custody_id"]},
            )
            try:
                update(owner, changes)
            except AuthorizationCeremonyConflict:
                conflicts.append(True)
                # Preserve the interrupted publication for durable inspection;
                # ordinary exception recovery is a separate owner transition.
                raise _InterruptedCommand from None
            self.fail("The two-row CAS accepted a changed original predecessor")

        with (
            patch.object(completion_write, "update_publication_custody", change_one_predecessor),
            self.network(
                (
                    dict(
                        access_token="disposable.publication.rollback",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
            self.assertRaises(_InterruptedCommand),
        ):
            self.refresh(previous, vault)
        current = self.inspect()
        self.assertEqual(conflicts, [True])
        self.assertEqual(self.durable_counts()["events"] - before["events"], 9)
        self.assertEqual(current.pointer, previous.pointer)
        self.assertEqual(current.lifecycle.state, "refreshing")
        self.assertEqual(current.custody[-1].state.status, "written")
        self.assertEqual(len(current.validations), len(previous.validations) + 1)
        prior = next(item for item in current.custody if item.state.status == "current")
        self.assertIn(prior, previous.custody)
