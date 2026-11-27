"""Fixed direct writes through the logical selected-storage operation port."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_commands import (
    DispatchDirectResource,
    ReserveDirectResource,
)

from . import test_direct_environment


class ClosedDirectCommandTests(unittest.TestCase):
    setUp = test_direct_environment.DirectEnvironmentTests.setUp

    def command(self):
        return ReserveDirectResource(
            self.base,
            {name: value for name, value in self.reservation.items() if name != "oauth_fences"},
        )

    def test_reservation_commits_without_generic_callback_and_is_independently_read(self):
        old_facts = self.facts
        with (
            patch.object(
                DeferredStorageSession,
                "admitted_transaction",
                side_effect=AssertionError("Fixed write used callback admission"),
            ),
            patch(
                "branespace.data_layer.common.authorization_journal.resource.projection_query."
                "resource_projection_inputs",
                side_effect=AssertionError("Repeated projection read"),
            ),
        ):
            result = self.logical_owner.execute_command(
                self.command(), environment=self.environment
            )
        self.assertEqual(result.reservation.payload, self.reservation)
        self.assertEqual(len(result.events), 1)
        self.assertIsNone(result.dispatch)
        with self.assertRaises(TransactionScopeError):
            old_facts.require_issued()
        observed = self.logical_owner.read_current(self.read_request)
        self.assertEqual(observed.invocation, result)
        with self.assertRaisesRegex(ValueError, "already_reserved"):
            self.logical_owner.execute_command(self.command(), environment=self.environment)

    def test_foreign_environment_cannot_replace_sealed_request(self):
        for environment in (
            replace(self.environment, invocation_id=str(uuid4())),
            replace(self.environment, command_origin="local.http"),
        ):
            with (
                self.subTest(environment=environment),
                self.assertRaises(
                    (TransactionScopeError, ValueError),
                ),
            ):
                self.logical_owner.execute_command(self.command(), environment=environment)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.direct_resource_invocations.get(self.read_request.invocation_id)
            )

    def test_dispatch_requires_exact_canonical_event_identity(self):
        result = self.logical_owner.execute_command(self.command(), environment=self.environment)
        command = DispatchDirectResource(
            self.base,
            (replace(result.events[0], id=str(uuid4())),),
            {},
        )
        with self.assertRaisesRegex(ValueError, "current_receipt_changed"):
            self.logical_owner.execute_command(command, environment=self.environment)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            current = session.direct_resource_invocations.get(self.read_request.invocation_id)
        self.assertEqual(current, result)

    def test_resource_event_updates_three_projections_in_one_guarded_statement(self):
        from pathlib import Path

        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with meter.enabled(), meter.measure("reserve"):
            reserved = self.logical_owner.execute_command(
                self.command(), environment=self.environment
            )
        writes = [
            call
            for call in meter.calls
            if call["method"] == "execute"
            and not call["driver_internal"]
            and any(site.endswith(":persist_resource_event") for site in call["sites"])
        ]
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.logical_owner.read_current(self.read_request).invocation, reserved)

    def test_changed_resource_frontier_rolls_back_all_three_projections_and_event(self):
        from branespace.data_layer.common.authorization_journal.resource import projection_batch
        from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
            OAuthResourceUseUnavailable,
        )

        write = projection_batch.persist_resource_event

        def change_frontier(access, changes):
            current, binding, (table, before, after) = changes
            stale = {**before, "last_sequence": before["last_sequence"] + 1}
            return write(access, (current, binding, (table, stale, after)))

        with (
            patch.object(projection_batch, "persist_resource_event", change_frontier),
            self.assertRaises(OAuthResourceUseUnavailable),
        ):
            self.logical_owner.execute_command(self.command(), environment=self.environment)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.direct_resource_invocations.get(self.read_request.invocation_id)
            )
            db = session._connection
            count = db.execute(
                "SELECT COUNT(*) FROM oauth_resource_use_global WHERE singleton=1"
            ).fetchone()
            self.assertEqual(count[0], 1)
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM oauth_resource_use_current WHERE resource_id=?",
                    (self.read_request.invocation_id,),
                ).fetchone()
            )
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM oauth_resource_use_bindings WHERE last_resource_id=?",
                    (self.read_request.invocation_id,),
                ).fetchone()
            )

    def test_postcommit_cleanup_failure_withholds_result_and_retires_owner(self):
        from branespace.data_layer.sqlite.transactions import fixed_refresh

        original = fixed_refresh.resource_write_phase

        @contextmanager
        def unconfirmed(*args, **kwargs):
            with original(*args, **kwargs) as native:
                session = native._session
                yield native
            session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            patch.object(fixed_refresh, "resource_write_phase", unconfirmed),
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            self.logical_owner.execute_command(self.command(), environment=self.environment)
        with self.assertRaises(TransactionScopeError):
            self.logical_owner.read_current(self.read_request)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            current = session.direct_resource_invocations.get(self.read_request.invocation_id)
        self.assertIsNotNone(current)
        self.assertEqual(len(current.events), 1)

    def test_projection_corruption_is_rejected_before_append(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
            ProjectionAccess,
        )
        from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
            OAuthResourceUseUnavailable,
        )

        original = ProjectionAccess.read
        for field, value in (
            ("projection_marker_complete", 0),
            ("projection_marker_singleton", None),
            ("projection_global_singleton", None),
            ("projection_global_sequence", -1),
            ("projection_current_resource_kind", "capability"),
            ("projection_first_id", str(uuid4())),
        ):

            def corrupt(access, *args, field=field, value=value, **kwargs):
                records = original(access, *args, **kwargs)
                return tuple(
                    dict(row, **{field: value})
                    if row.get("record_role") == "projection_state"
                    else row
                    for row in records
                )

            with (
                self.subTest(field=field),
                patch.object(ProjectionAccess, "read", corrupt),
                self.assertRaises(
                    OAuthResourceUseUnavailable,
                ),
            ):
                self.logical_owner.execute_command(self.command(), environment=self.environment)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.direct_resource_invocations.get(self.read_request.invocation_id)
            )

    def test_projection_witness_is_one_use_and_failed_reuse_rolls_back_append(self):
        from branespace.data_layer.common.authorization_journal.resource import current_projection
        from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
            OAuthResourceUseUnavailable,
        )
        from branespace.data_layer.sqlite.substrate.events import store

        original, captured = current_projection.project_event, []

        def twice(connection, event, **values):
            captured.append(values["_witness"])
            original(connection, event, **values)
            original(connection, event, **values)

        with (
            patch.object(store, "project_resource_event", twice),
            self.assertRaises(OAuthResourceUseUnavailable),
        ):
            self.logical_owner.execute_command(self.command(), environment=self.environment)
        self.assertEqual(len(captured), 1)
        with self.assertRaises(TransactionScopeError):
            captured[0].phase.require_scope(captured[0].phase.scope)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.direct_resource_invocations.get(self.read_request.invocation_id)
            )

    def test_existing_binding_requires_its_canonical_first_event_and_valid_counts(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
            ProjectionAccess,
        )
        from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
            OAuthResourceUseUnavailable,
        )

        committed = self.logical_owner.execute_command(self.command(), environment=self.environment)
        original = ProjectionAccess.read
        for field, value in (
            ("projection_binding_first_event_id", str(uuid4())),
            ("projection_binding_held_refresh_count", -1),
            ("projection_binding_held_replacement_count", 2),
            ("projection_first_id", None),
        ):

            def corrupt(access, *args, field=field, value=value, **kwargs):
                rows = original(access, *args, **kwargs)
                return tuple(
                    dict(row, **{field: value})
                    if row.get("record_role") == "projection_state"
                    else row
                    for row in rows
                )

            with (
                self.subTest(field=field),
                patch.object(ProjectionAccess, "read", corrupt),
                self.assertRaises(
                    OAuthResourceUseUnavailable,
                ),
            ):
                self.logical_owner.execute_command(self.command(), environment=self.environment)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.direct_resource_invocations.get(self.read_request.invocation_id), committed
            )

    def test_missing_projection_consumption_cannot_commit_canonical_event(self):
        from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
            OAuthResourceUseUnavailable,
        )
        from branespace.data_layer.sqlite.substrate.events import store

        with (
            patch.object(store, "project_resource_event"),
            self.assertRaises(OAuthResourceUseUnavailable),
        ):
            self.logical_owner.execute_command(self.command(), environment=self.environment)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.direct_resource_invocations.get(self.read_request.invocation_id)
            )

    def test_fixed_append_omits_savepoints_and_caught_failure_cannot_commit(self):
        from branespace.data_layer.common.authorization_journal.resource import current_projection
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.data_layer.sqlite.governance.authorizations.direct_invocations import (
            SQLiteDirectResourceInvocationStore,
        )
        from branespace.data_layer.sqlite.substrate.events import store

        projected, statements = [], []
        append = SQLiteDirectResourceInvocationStore._append
        lookup = LeaseConnection.__getattr__

        def observe(connection, name):
            method = lookup(connection, name)
            if name != "execute":
                return method

            def execute(statement, *args, **kwargs):
                statements.append(statement.split()[0].upper())
                return method(statement, *args, **kwargs)

            return execute

        def fail_after_projection(connection, event, **values):
            current_projection.project_event(connection, event, **values)
            projected.append(event)
            raise RuntimeError("injected completed projection failure")

        def swallow(journal, *args, **kwargs):
            try:
                return append(journal, *args, **kwargs)
            except RuntimeError:
                return projected[-1]

        with (
            patch.object(LeaseConnection, "__getattr__", observe),
            patch.object(store, "project_resource_event", fail_after_projection),
            patch.object(SQLiteDirectResourceInvocationStore, "_append", swallow),
            self.assertRaises(TransactionScopeError),
        ):
            self.logical_owner.execute_command(self.command(), environment=self.environment)
        self.assertEqual(len(projected), 1)
        self.assertNotIn("SAVEPOINT", statements)
        self.assertNotIn("RELEASE", statements)
        self.assertIn("ROLLBACK", statements)
        self.assertNotIn("COMMIT", statements)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.direct_resource_invocations.get(self.read_request.invocation_id)
            )

    def _prompt_domains(self):
        provider = self.fixture.runtime._publication_metadata.storage_provider
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            result = {
                kind: session.observe_prompt_reads(dependency=kind)
                for kind in ("history", "catalog", "authorization")
            }
        self.assertTrue(all(value is not None for value in result.values()))
        return result

    def _track_prompt_domains(self):
        provider = self.fixture.runtime._publication_metadata.storage_provider
        for kind in ("history", "catalog", "authorization"):
            self.addCleanup(provider.local_changes.track_prompt_dependency(kind))
        return self._prompt_domains()

    def test_fixed_resource_append_keeps_provenance_and_reads_new_custody(self):
        permissions = self.facts.permissions
        before = self._track_prompt_domains()
        result = self.logical_owner.execute_command(self.command(), environment=self.environment)
        after = self._prompt_domains()
        self.assertEqual(after["catalog"], before["catalog"])
        self.assertEqual(after["authorization"], before["authorization"])
        self.assertNotEqual(after["history"], before["history"])
        current = self.logical_owner.read_current(self.read_request)
        self.assertEqual(current.invocation, result)
        self.assertEqual(len(current.invocation.events), 1)
        self.assertEqual(current.permissions, permissions)

    def test_fixed_resource_append_failure_invalidates_domains_and_rolls_back(self):
        from branespace.data_layer.common.authorization_journal.resource.current_projection import (
            _DirectProjectionWitness,
        )

        before = self._track_prompt_domains()
        with (
            patch.object(
                _DirectProjectionWitness,
                "require_consumed",
                side_effect=RuntimeError("synthetic append acknowledgement failure"),
            ),
            self.assertRaises(RuntimeError),
        ):
            self.logical_owner.execute_command(self.command(), environment=self.environment)
        after = self._prompt_domains()
        self.assertTrue(all(after[kind] != before[kind] for kind in before))
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.direct_resource_invocations.get(self.read_request.invocation_id)
            )

    def test_generic_resource_journal_still_invalidates_all_domains(self):
        before = self._track_prompt_domains()
        with self.fixture.reopen().session() as session:
            result = session.direct_resource_invocations.reserve(
                base=self.base,
                reservation=self.reservation,
                require_current=lambda: None,
            )
        after = self._prompt_domains()
        self.assertTrue(all(after[kind] != before[kind] for kind in before))
        self.assertEqual(len(result.events), 1)

    def _assert_substituted_append_invalidates(self, target, name, mutation):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        provider = self.fixture.runtime._publication_metadata.storage_provider
        observed = self.enterContext(
            PreparationObservations(
                provider=provider,
                history=self.fixture.runtime._publication_metadata.history,
                require_local=lambda: None,
            )
        )
        reads = []

        def checked_connections():
            with (
                provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):

                def read():
                    reads.append(True)
                    return session.connections.list_records()

                return observed.read_in_session(
                    session, "direct-connections", read, dependency="catalog"
                )

        before = checked_connections()
        domains = self._track_prompt_domains()
        with patch.object(target, name, mutation):
            result = self.logical_owner.execute_command(
                self.command(), environment=self.environment
            )
        self.assertEqual(len(result.events), 1)
        after = self._prompt_domains()
        self.assertNotEqual(after["catalog"], domains["catalog"])
        self.assertNotEqual(after["authorization"], domains["authorization"])
        self.assertNotEqual(checked_connections(), before)
        self.assertEqual(len(reads), 2)

    def test_substituted_journal_append_does_not_preserve_old_connection_facts(self):
        from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
            DirectResourceInvocationJournal,
        )

        original = DirectResourceInvocationJournal._append_owned

        def changed(journal, *args, **kwargs):
            result = original(journal, *args, **kwargs)
            journal._connection.execute(
                "UPDATE connections SET display_name='changed by custom append'"
            )
            return result

        self._assert_substituted_append_invalidates(
            DirectResourceInvocationJournal,
            "_append_owned",
            changed,
        )

    def test_substituted_event_projection_does_not_preserve_old_connection_facts(self):
        from branespace.data_layer.sqlite.substrate.events import store

        original = store.project_resource_event

        def changed(connection, *args, **kwargs):
            result = original(connection, *args, **kwargs)
            connection.execute("UPDATE connections SET display_name='changed by custom projection'")
            return result

        self._assert_substituted_append_invalidates(store, "project_resource_event", changed)
