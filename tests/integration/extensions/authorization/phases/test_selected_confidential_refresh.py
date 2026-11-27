"""One confidential-client refresh contract on each selected storage adapter."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.authorizations.lifecycle import refresh_credentials
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    maintenance_scope,
    refresh_grant_key,
)
from tests.integration.extensions.authorization.lifecycle import test_selected_refresh as selected
from tests.integration.extensions.authorization.registration_storage import selection_fixture
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.substrate.restore.mysql import test_authorization_contracts as mysql
from tests.integration.substrate.restore.oracle import test_authorization_contracts as oracle
from tests.integration.substrate.restore.sqlserver import test_authorization_contracts as sqlserver


class ConfidentialRefreshContract(CallbackRecoveryFixture):
    client_auth_method = "client_secret_basic"
    initial = selected.SelectedRefreshContract.initial
    refresh = selected.SelectedRefreshContract.refresh
    latest_operation = selected.SelectedRefreshContract.latest_operation
    latest_effect = selected.SelectedRefreshContract.latest_effect
    binding_approval = selected.SelectedRefreshContract.binding_approval
    assert_durable_current = selected.SelectedRefreshContract.assert_durable_current

    def documents(self):
        resource, issuer = super().documents()
        issuer["token_endpoint_auth_methods_supported"] = [self.client_auth_method]
        return resource, issuer

    @contextmanager
    def client_vault(self):
        vault = Mock()
        vault.read_secret.return_value = SecretValue("disposable-selected-client-secret")
        with (
            patch.object(exchange, "default_secret_vault_registry", return_value=vault),
            patch.object(refresh_credentials, "default_secret_vault_registry", return_value=vault),
        ):
            yield vault

    def test_successive_confidential_rotations_preserve_binding_and_replay(self):
        with self.client_vault() as client, self.initial() as (previous, vault):
            # A failed rotation must stop: the next requires its accepted state.
            for _ in range(3):
                client.read_secret.reset_mock()
                with self.network(
                    (
                        dict(
                            access_token="disposable-selected-refreshed",
                            token_type="Bearer",
                            expires_in=110,
                        ),
                    )
                ):
                    current = self.refresh(previous, vault)
                self.assertEqual(current.lifecycle.state, "ready")
                self.assertEqual(current.binding, previous.binding)
                self.assertEqual(current.pointer_revision, previous.pointer_revision + 1)
                self.assertEqual(self.latest_operation(current).state.outcome, "succeeded")
                self.assertEqual(len(self.sockets), 1)
                client.read_secret.assert_called_once_with(SecretRef.parse(self.client_secret_ref))
                self.assert_durable_current(current)
                previous = current

    def test_complete_history_dependency_batches_cross_physical_chunks(self):
        from branespace.data_layer.common.authorization_journal.ceremony.history import dependencies

        selected = []
        select = dependencies.HistoryDependencies._select

        def acquire(owner, statement, parameters, maximum):
            selected.append((statement, maximum))
            return select(owner, statement, parameters, maximum)

        with (
            patch.object(dependencies, "_KEYS", 2),
            patch.object(dependencies, "_ROWS", 2),
            patch.object(dependencies.HistoryDependencies, "_select", acquire),
        ):
            self.test_successive_confidential_rotations_preserve_binding_and_replay()
        self.assertTrue(any("direct_connection" in sql for sql, _ in selected))
        self.assertTrue(any("r.ordinal" in sql for sql, _ in selected))
        self.assertTrue(all(maximum <= 4 for _, maximum in selected))

    def test_complete_disconnect_inventory_keeps_old_rotation_custody_across_chunks(self):
        self._disconnect_rotation_inventory(complete_inventory=True)

    def test_original_disconnect_inventory_keeps_old_rotation_custody_across_chunks(self):
        self._disconnect_rotation_inventory(complete_inventory=False)

    def _disconnect_rotation_inventory(self, *, complete_inventory):
        from branespace.app.services.governance.authorizations.custody import credentials
        from branespace.app.services.governance.authorizations.lifecycle import disconnect
        from branespace.data_layer.common.authorization_journal.ceremony.history import dependencies
        from tests.integration.extensions.authorization.registration_storage.test_disconnect import (
            DisconnectContract,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            for _ in range(4):
                with self.network(
                    (
                        dict(
                            access_token="disposable-old-custody",
                            token_type="Bearer",
                            expires_in=110,
                        ),
                    )
                ):
                    previous = self.refresh(previous, vault)
            complete = self.inspect()
            inventory = {item.record["subject_id"] for item in complete.custody}
            self.assertGreaterEqual(len(inventory), 6)
            self.assertTrue(any(item.state.status == "proven_deleted" for item in complete.custody))
            with (
                DisconnectContract.complete_disconnect_commands(self, enabled=complete_inventory),
                patch.object(dependencies, "_KEYS", 2),
                patch.object(dependencies, "_ROWS", 2),
                patch.object(credentials, "default_secret_vault_registry", return_value=vault),
            ):
                current = disconnect.disconnect_oauth_authorization(
                    home=self.home,
                    connection_id=self.connection.connection_id,
                    storage_provider=self.reopen(),
                )
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual({item.record["subject_id"] for item in current.custody}, inventory)
            self.assertTrue(all(item.state.status == "proven_deleted" for item in current.custody))
            self.assertEqual(vault.values, {})
            self.assertEqual(self.inspect(), current)

    def test_revoked_maintenance_grant_during_client_read_prevents_dispatch(self):
        with self.client_vault() as client, self.initial() as (previous, vault):
            authority = maintenance_scope(
                binding=previous.binding, approval=self.binding_approval(previous)
            )
            client.read_secret.reset_mock()

            def revoke(ref):
                self.assertEqual(ref, SecretRef.parse(self.client_secret_ref))
                with self.reopen().session() as session:
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")
                return SecretValue("disposable-selected-client-secret")

            client.read_secret.side_effect = revoke
            with self.network(()):
                current = self.refresh(previous, vault)
            self.assertEqual(self.sockets, [])
            self.assertFalse(self.latest_effect(current).state.dispatched)
            self.assertEqual(self.latest_operation(current).state.outcome, "no_effect")
            self.assertEqual(current.pointer, previous.pointer)
            self.assertIsNone(current.lease.operation_id)
            client.read_secret.assert_called_once_with(SecretRef.parse(self.client_secret_ref))
            self.assert_durable_current(current)

    def test_fixed_receipt_commit_then_revocation_preserves_reservation_before_cancellation(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
            ReserveRefresh,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            authority = maintenance_scope(
                binding=previous.binding, approval=self.binding_approval(previous)
            )
            adopted, original = [], refresh_receipts._adopt

            def revoke_after_adoption(attempt, command, result):
                original(attempt, command, result)
                if type(command) is ReserveRefresh and result.reservation is not None:
                    adopted.append(attempt._effect)
                    with self.reopen().session() as session:
                        ScopedPermissionGrantService(
                            grants=session.scoped_permissions,
                            events=session.events,
                            transactions=session,
                        ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")

            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(refresh_receipts, "_adopt", revoke_after_adoption),
                self.network(()),
            ):
                current = self.refresh(previous, vault)
            self.assertEqual(len(adopted), 1)
            self.assertEqual(adopted[0].state.stage, "reserved")
            self.assertEqual(self.sockets, [])
            self.assertEqual(self.latest_operation(current).state.outcome, "no_effect")
            self.assertEqual(current.pointer, previous.pointer)
            self.assert_durable_current(current)

    def test_fixed_refresh_returns_five_exact_independent_event_receipts(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            LogicalRefreshSession,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
            ReadRefreshReceipt,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            original, acknowledged = LogicalRefreshSession.read_oauth_refresh_current, []

            def read_receipt(owner, request):
                result = original(owner, request)
                if type(request) is ReadRefreshReceipt:
                    self.assertEqual(result.facts.receipt, request.expected_event)
                    self.assertIsNone(result.facts.ceremony.authority)
                    self.assertIsNone(result.facts.inputs)
                    acknowledged.append(result.facts.receipt)
                return result

            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(LogicalRefreshSession, "read_oauth_refresh_current", read_receipt),
                self.network(
                    (
                        dict(
                            access_token="disposable-fixed-receipt-success",
                            token_type="Bearer",
                            expires_in=110,
                        ),
                    )
                ),
            ):
                current = self.refresh(previous, vault)
            self.assertEqual(len(acknowledged), 5)
            self.assertEqual(len({event.id for event in acknowledged}), 5)
            self.assertEqual(
                [event.sequence for event in acknowledged],
                sorted(event.sequence for event in acknowledged),
            )
            self.assertEqual(current.binding, previous.binding)
            self.assertEqual(current.pointer_revision, previous.pointer_revision + 1)
            self.assertEqual(self.latest_operation(current).state.outcome, "succeeded")
            self.assert_durable_current(current)

    def test_fixed_refresh_partial_graph_batch_aborts_entire_command(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.commands import (
            fixed_writes,
        )

        class InterruptedCommand(BaseException):
            pass

        insert, interrupted = fixed_writes._insert_rows, []

        def fail_after_branes(owner, table, columns, values):
            insert(owner, table, columns, values)
            if table == "branes":
                self.assertTrue(owner._observed_phase._whole_command)
                interrupted.append(True)
                raise InterruptedCommand

        with self.client_vault(), self.initial() as (previous, vault):
            audited = self.inspect()
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                before = session.events.list_events()
            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(fixed_writes, "_insert_rows", fail_after_branes),
                self.network(()),
                self.assertRaises(InterruptedCommand),
            ):
                self.refresh(previous, vault)
            self.assertEqual(interrupted, [True])
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.events.list_events(), before)
            self.assertEqual(self.inspect(), audited)
            self.assertEqual(self.sockets, [])

    def test_fixed_refresh_already_fresh_reservation_has_no_mutation_or_receipt(self):
        from dataclasses import replace

        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            LogicalRefreshSession,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
            ReadRefreshReceipt,
            ReserveRefresh,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            original, results = LogicalRefreshSession.read_oauth_refresh_current, []

            def current_only(owner, request):
                self.assertIsNot(type(request), ReadRefreshReceipt)
                return original(owner, request)

            def already_fresh(attempt, request):
                self.assertIs(type(request), ReserveRefresh)
                # The exact current credential outlives this shorter work item.
                request = replace(request, dependent_deadline_epoch_ms=request.now_epoch_ms + 1000)
                result = refresh_receipts.execute_transition(attempt, request)
                results.append(result)
                return result

            with (
                patch.object(refresh._RefreshAttempt, "_transition", already_fresh),
                patch.object(LogicalRefreshSession, "read_oauth_refresh_current", current_only),
                self.network(()),
            ):
                current = self.refresh(previous, vault)
            (result,) = results
            self.assertIsNone(result.reservation)
            self.assertIsNone(result.receipt)
            self.assertEqual(result.value, result.before)
            self.assertEqual(current.pointer, previous.pointer)
            self.assertEqual(current.last_event_id, previous.last_event_id)
            self.assertEqual(self.sockets, [])
            self.assert_durable_current(current)

    def test_fixed_refresh_acquisition_cannot_rebaseline_an_unowned_write(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.data_layer.common.authorization_journal.phase.acquisition import (
            RefreshPhaseReader,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            original, changed = RefreshPhaseReader.acquire, []

            def acquired(reader, session, **values):
                result = original(reader, session, **values)
                if session.transactions._scope is not None and not changed:
                    changed.append(
                        session.events.append(
                            event_type="fixture.refresh.receipt_unowned_probe.v1",
                            source="fixture",
                            actor_id=None,
                            payload={},
                        )
                    )
                return result

            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(RefreshPhaseReader, "acquire", acquired),
                self.network(()),
                self.assertRaises(refresh.OAuthRefreshUnavailable),
            ):
                self.refresh(previous, vault)
            self.assertEqual(len(changed), 1)
            self.assertEqual(self.sockets, [])
            self.assert_durable_current(previous)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertIsNone(session.events.get_event(changed[0].id))

    def test_fixed_receipt_publication_then_denial_does_not_resettle_committed_state(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
            PublishRefreshCandidate,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            authority = maintenance_scope(
                binding=previous.binding, approval=self.binding_approval(previous)
            )
            published, original = [], refresh_receipts._adopt

            def deny_after_publication(attempt, command, result):
                original(attempt, command, result)
                if type(command) is PublishRefreshCandidate:
                    published.append(result.value)
                    with self.reopen().session() as session:
                        ScopedPermissionGrantService(
                            grants=session.scoped_permissions,
                            events=session.events,
                            transactions=session,
                        ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")
                    raise refresh.OAuthRefreshUnavailable

            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(refresh_receipts, "_adopt", deny_after_publication),
                self.network(
                    (
                        dict(
                            access_token="disposable-receipt-publication",
                            token_type="Bearer",
                            expires_in=110,
                        ),
                    )
                ),
                self.assertRaises(refresh.OAuthRefreshUnavailable),
            ):
                self.refresh(previous, vault)
            self.assertEqual(len(published), 1)
            self.assertEqual(published[0].lifecycle.state, "ready")
            self.assertEqual(self.latest_operation(published[0]).state.outcome, "succeeded")
            self.assertEqual(published[0].pointer_revision, previous.pointer_revision + 1)
            self.assert_durable_current(published[0])

    def test_fixed_receipt_missing_acknowledgement_never_retries_committed_reservation(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            LogicalRefreshSession,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
            ReadRefreshReceipt,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            original, attempts = LogicalRefreshSession.read_oauth_refresh_current, []

            def lose_receipt(owner, request):
                if type(request) is ReadRefreshReceipt:
                    attempts.append(request.expected_event)
                    raise AuthorizationCeremonyUnavailable
                return original(owner, request)

            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(LogicalRefreshSession, "read_oauth_refresh_current", lose_receipt),
                self.network(()),
                self.assertRaises(refresh.OAuthRefreshOutcomeUnknown),
            ):
                self.refresh(previous, vault)
            current = self.inspect()
            self.assertEqual(len(attempts), 1)
            self.assertEqual(current.lifecycle.state, "refreshing")
            (effect,) = (
                e
                for e in current.effects
                if e.record.payload["operation_id"] == attempts[0].payload["operation_id"]
            )
            self.assertEqual(effect.state.stage, "reserved")
            self.assertEqual(current.pointer, previous.pointer)
            self.assertEqual(self.sockets, [])
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                actual = session.authorization_ceremony_store(
                    require_parents_current=lambda *args: self.fail("Readback attempted authority"),
                    require_presenter_decision=lambda *args: self.fail(
                        "Readback attempted authority"
                    ),
                    require_coordinator_start=lambda *args: self.fail(
                        "Readback attempted authority"
                    ),
                ).get_current_operation(attempts[0].payload["operation_id"])
            self.assertIsNotNone(actual)
            self.assertEqual(actual.pointer, previous.pointer)


class SQLiteConfidentialRefreshTests(ConfidentialRefreshContract, unittest.TestCase):
    setUp = selection_fixture.SelectionFixture.sqlite_setup
    reopen = selected.storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLConfidentialRefreshTests(ConfidentialRefreshContract, unittest.TestCase):
    setUp = selection_fixture.SelectionFixture.postgres_setup
    reopen = selected.storage.PostgreSQLConversationStorageTests.reopen


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "disposable Oracle required")
class OracleConfidentialRefreshTests(
    ConfidentialRefreshContract, oracle._OracleAuthorizationFixture
):
    pass


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"), "disposable MySQL required")
class MySQLConfidentialRefreshTests(ConfidentialRefreshContract, mysql._MySQLAuthorizationFixture):
    pass


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_SQLSERVER_FIXTURE"), "disposable SQL Server required"
)
class SQLServerConfidentialRefreshTests(
    ConfidentialRefreshContract, sqlserver._SQLServerAuthorizationFixture
):
    pass
