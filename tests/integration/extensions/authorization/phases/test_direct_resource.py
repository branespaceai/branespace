"""Selected direct OAuth invocation and writer facts on every storage adapter."""

import os
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.capabilities.admissions.observations import (
    PermissionAdmissionObservation,
)
from branespace.data_layer.common.authorization_journal.resource.observation import (
    ResourcePhaseReader,
)
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.registration_storage import selection_fixture
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.substrate.restore.mysql import test_authorization_contracts as mysql
from tests.integration.substrate.restore.oracle import test_authorization_contracts as oracle
from tests.integration.substrate.restore.sqlserver import test_authorization_contracts as sqlserver

from .direct_resource_contract import SelectedDirectResourceContract


class _WriterFactsContract:
    replacement_begin = "BEGIN"
    savepoint_begin = "SAVEPOINT oauth_resource_writer_probe"
    savepoint_rollback = "ROLLBACK TO SAVEPOINT oauth_resource_writer_probe"
    savepoint_release = "RELEASE SAVEPOINT oauth_resource_writer_probe"

    @staticmethod
    def commit_replacement_transaction(connection):
        connection.commit()

    @staticmethod
    def transaction_control_errors():
        return (sqlite3.DatabaseError, TransactionScopeError)

    def prepare_storage_owner(self):
        self.assertIsNotNone(self.provider.connection_owner)

    @staticmethod
    def active_storage_leases(provider):
        return provider.connection_owner.state().active

    def test_writer_permission_facts_are_exact_and_retire_before_journal_mutation(self):
        captured = []
        original = PermissionAdmissionObservation.for_writer_facts

        @contextmanager
        def capture(**values):
            use = {
                key: values[key]
                for key in ("home", "provider", "runtime", "caller_plugin_id", "capability_name")
            }
            with original(**values) as observation:
                self.assertIs(observation.require_grants(**use), values["facts"].permissions)
                if not captured:
                    session = values["session"]
                    foreign = SimpleNamespace(
                        transactions=session.transactions,
                        _connection=session._connection,
                        require_coherent_read=session.require_coherent_read,
                    )
                    for changed in (
                        dict(session=foreign),
                        dict(scope=object()),
                        dict(checkpoint=(object(), object())),
                    ):
                        with (
                            self.subTest(writer_fields=tuple(changed)),
                            self.assertRaises((PermissionGrantReadError, TransactionScopeError)),
                            original(**(values | changed)),
                        ):
                            self.fail("Foreign writer facts were released.")
                    for changed in (
                        dict(provider=object()),
                        dict(home=use["home"] / "foreign"),
                        dict(runtime=replace(use["runtime"])),
                        dict(caller_plugin_id="fixture.foreign"),
                        dict(capability_name="fixture.foreign"),
                    ):
                        with (
                            self.subTest(fields=tuple(changed)),
                            self.assertRaises(PermissionGrantReadError),
                        ):
                            observation.require_grants(**(use | changed))
                    with ThreadPoolExecutor(max_workers=1) as executor:
                        future = executor.submit(observation.require_grants, **use)
                        with self.assertRaises(PermissionGrantReadError):
                            future.result(timeout=1)
                captured.append((observation, use))
                yield observation
            with self.assertRaises(PermissionGrantReadError):
                observation.require_grants(**use)

        with (
            self.ready_resource() as (_, vault),
            patch.object(PermissionAdmissionObservation, "for_writer_facts", side_effect=capture),
            self.observe_effect_leases(vault) as effects,
        ):
            invoked, socket, _ = self.invoke_resource(vault, pre_handler_check=lambda: None)
        self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
        self.assertGreaterEqual(len(captured), 3)
        self.assertEqual(len(socket.sent), 1)
        self.assert_effects_released(effects)
        for observation, use in captured:
            with self.assertRaises(PermissionGrantReadError):
                observation.require_grants(**use)

    def test_genuinely_issued_writer_facts_cannot_cross_into_another_writer(self):
        original = PermissionAdmissionObservation.for_writer_facts
        first, rejected = [], []

        @contextmanager
        def checked(**values):
            if not first:
                first.append(values["facts"])
            elif values["facts"] is not first[0]:
                # Keep a real issued fact object alive after its original phase.
                # The current writer's new checkpoint must not re-admit it.
                first[0].require_issued()
                with (
                    self.assertRaises(PermissionGrantReadError),
                    original(**(values | {"facts": first[0]})),
                ):
                    self.fail("An earlier writer's facts admitted current authority.")
                with self.assertRaises(PermissionGrantReadError):
                    values["session"].direct_resource_invocations._require_observed(
                        first[0].invocation_id,
                        (
                            first[0],
                            values["session"].transactions._storage_phase,
                            values["checkpoint"],
                        ),
                    )
                rejected.append(True)
            with original(**values) as observation:
                yield observation

        with (
            self.ready_resource() as (_, vault),
            patch.object(PermissionAdmissionObservation, "for_writer_facts", checked),
        ):
            invoked, socket, _ = self.invoke_resource(vault, pre_handler_check=lambda: None)
        self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
        self.assertGreaterEqual(len(rejected), 2)
        self.assertEqual(len(socket.sent), 1)

    def _reject_write_after_resource_acquisition(
        self, *, rollback=False, replace_transaction=False
    ):
        acquired = []
        replacements = []
        probe_actions = []
        original = ResourcePhaseReader.acquire

        def acquire(reader, session, **values):
            result = original(reader, session, **values)
            transactions = session.transactions
            if transactions._scope is None or acquired:
                return result
            if transactions._storage_phase is not None:
                self.assertIs(transactions._storage_phase.scope, transactions._scope)
            acquired.append(values["invocation_id"])

            def write():
                session.events.append(
                    event_type="fixture.oauth.writer_probe.v1",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )
                probe_actions.append("write")

            if replace_transaction:
                connection = session._connection

                def begin():
                    cursor = connection.cursor()
                    try:
                        cursor.execute(self.replacement_begin)
                    finally:
                        cursor.close()

                for name, action in (
                    ("commit", lambda: self.commit_replacement_transaction(connection)),
                    ("begin", begin),
                ):
                    try:
                        action()
                    except self.transaction_control_errors():
                        replacements.append((name, "rejected"))
                    else:
                        replacements.append((name, "returned"))
            elif rollback:
                cursor = session._connection.cursor()
                try:
                    cursor.execute(self.savepoint_begin)
                    probe_actions.append("savepoint")
                    write()
                    cursor.execute(self.savepoint_rollback)
                    probe_actions.append("rollback")
                    if self.savepoint_release is not None:
                        cursor.execute(self.savepoint_release)
                        probe_actions.append("release")
                finally:
                    cursor.close()
            else:
                write()
            return result

        with (
            self.ready_resource() as (_, vault),
            patch.object(ResourcePhaseReader, "acquire", acquire),
            patch.object(vault, "read_secret", wraps=vault.read_secret) as secret,
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertEqual(len(acquired), 1)
        if replace_transaction:
            self.assertEqual([name for name, _ in replacements], ["commit", "begin"])
        elif rollback:
            expected_actions = ["savepoint", "write", "rollback"]
            if self.savepoint_release is not None:
                expected_actions.append("release")
            self.assertEqual(probe_actions, expected_actions)
        else:
            self.assertEqual(probe_actions, ["write"])
        expected = (
            "outcome_unknown" if ("commit", "returned") in replacements else "provider_failed"
        )
        self.assertEqual(invoked.invocation_state, expected)
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(socket.sent, [])
        secret.assert_not_called()
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.direct_resource_invocations.get(acquired[0]))
            self.assertEqual(
                session.events.list_events_by_type(event_types=("fixture.oauth.writer_probe.v1",)),
                (),
            )

    def test_write_after_resource_facts_cannot_rebaseline_writer_authority(self):
        self._reject_write_after_resource_acquisition(rollback=False)

    def test_savepoint_rollback_after_resource_facts_cannot_rebaseline_writer_authority(self):
        self._reject_write_after_resource_acquisition(rollback=True)

    def test_transaction_replacement_after_resource_facts_cannot_reuse_writer_authority(self):
        self._reject_write_after_resource_acquisition(replace_transaction=True)


class SQLiteDirectResourceTests(
    _WriterFactsContract, SelectedDirectResourceContract, unittest.TestCase
):
    reopen = storage.SQLiteConversationStorageTests.reopen

    def setUp(self):
        if self._testMethodName == (
            "test_success_settlement_writer_rechecks_permission_after_marker_inspection"
        ):
            self.resource_risk_class = "medium"
        selection_fixture.SelectionFixture.sqlite_setup(self)

    def test_prompt_ceremony_eliminates_repeated_sql_and_rechecks_local_graph_changes(self):
        from .resource_retention import verify_prompt_ceremony_reuse

        verify_prompt_ceremony_reuse(self)

    def test_prompt_ceremony_rechecks_foreign_graph_changes(self):
        from .resource_retention import verify_prompt_ceremony_reuse

        verify_prompt_ceremony_reuse(self, foreign=True)

    def test_foreign_graph_write_between_probe_and_resource_guard_is_rejected(self):
        from .resource_retention import verify_foreign_write_before_resource_guard

        verify_foreign_write_before_resource_guard(self)

    def test_prompt_ceremony_substituted_validator_forces_fresh_replay(self):
        from .resource_retention import verify_prompt_ceremony_reuse

        verify_prompt_ceremony_reuse(self, substituted=True)

    def test_public_journal_signatures_use_native_fences_without_private_arguments(self):
        from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
            DirectResourceInvocationJournal,
        )
        from branespace.data_layer.sqlite.agents.conversation_turns import composition

        original = composition.SQLiteDirectResourceInvocationStore
        commands, fences = [], []

        class PublicJournal:
            # Reuse fixed repository mechanics without inheriting the optional
            # shared implementation or accepting its private command argument.
            _transaction = DirectResourceInvocationJournal._transaction
            _append_owned = DirectResourceInvocationJournal._append_owned
            _require_fence = DirectResourceInvocationJournal._require_fence
            _require_readback = DirectResourceInvocationJournal._require_readback
            _current = DirectResourceInvocationJournal._current
            _transition_result = DirectResourceInvocationJournal._transition_result

            def __init__(self, connection, *, transactions):
                self._connection = self.connection = connection
                self._transactions = self.transactions = transactions
                self._native = original(connection, transactions=transactions)
                self.get = self._native.get
                self.get_if_direct = self._native.get_if_direct
                self.prepare_oauth_fences = self._native.prepare_oauth_fences
                self._append = self._native._append

            def require_oauth_fence(self, reservation):
                fences.append((commands[-1], reservation.payload["invocation_id"]))
                self._native.require_oauth_fence(reservation)

            def reserve(self, *, base, reservation, require_current):
                commands.append("reserve")
                return DirectResourceInvocationJournal.reserve(
                    self, base=base, reservation=reservation, require_current=require_current
                )

            def mark_dispatch(
                self, *, expected, base, protected_resource_dispatch, require_current
            ):
                commands.append("mark_dispatch")
                return DirectResourceInvocationJournal.mark_dispatch(
                    self,
                    expected=expected,
                    base=base,
                    protected_resource_dispatch=protected_resource_dispatch,
                    require_current=require_current,
                )

            def settle(self, *, expected, base, settlement, require_evidence):
                commands.append("settle")
                return DirectResourceInvocationJournal.settle(
                    self,
                    expected=expected,
                    base=base,
                    settlement=settlement,
                    require_evidence=require_evidence,
                )

        self.assertFalse(issubclass(PublicJournal, DirectResourceInvocationJournal))
        with (
            self.ready_resource() as (_, vault),
            patch.object(composition, "SQLiteDirectResourceInvocationStore", PublicJournal),
            self.observe_effect_leases(vault) as effects,
        ):
            # A caller callback deliberately selects the generic public journal
            # protocol; the closed native command has its own exact-reader tests.
            invoked, socket, _ = self.invoke_resource(vault, pre_handler_check=lambda: None)
        self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
        self.assertEqual(commands, ["reserve", "mark_dispatch", "settle"])
        self.assertEqual([name for name, _ in fences], ["reserve", "mark_dispatch"])
        self.assertEqual(len(socket.sent), 1)
        self.assert_effects_released(effects)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            record = session.direct_resource_invocations.get(fences[0][1])
            self.assertIsNotNone(record)
            self.assertEqual(record.settlement["state"], "succeeded")

    def test_success_settlement_cannot_rebaseline_an_older_acknowledgement(self):
        from branespace.app.services.governance.capabilities.invocations import oauth

        original_write = oauth._DirectInvocation.write
        original_settle = oauth._DirectInvocation.settle
        reserved, substitutions = [], []

        def write(owner, operation, **values):
            result = original_write(owner, operation, **values)
            if operation == "reserve":
                reserved.append(result)
            return result

        def settle(owner, *, state, **values):
            if state == "succeeded":
                self.assertEqual(len(reserved), 1)
                self.assertIsNone(reserved[0].dispatch)
                self.assertIsNotNone(owner.record.dispatch)
                owner.record = reserved[0]
                substitutions.append(owner.envelope.invocation_id)
            return original_settle(owner, state=state, **values)

        with (
            self.ready_resource() as (_, vault),
            patch.object(oauth._DirectInvocation, "write", write),
            patch.object(oauth._DirectInvocation, "settle", settle),
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertEqual(len(substitutions), 1)
        self.assertEqual(invoked.invocation_state, "outcome_unknown")
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(len(socket.sent), 1)
        self.assertEqual(
            [item.invocation_state for item in self.resource_traces()],
            ["reserved", "dispatch_started", "outcome_unknown"],
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            record = session.direct_resource_invocations.get(substitutions[0])
            self.assertEqual(record.settlement["state"], "outcome_unknown")
            self.assertIsNone(record.settlement["response_admission_digest"])

    def test_success_settlement_writer_rechecks_permission_after_marker_inspection(self):
        from branespace.app.services.governance.capabilities.invocations import oauth
        from branespace.app.services.governance.permissions.commands import revoke_permission

        original_write = oauth._DirectInvocation.write
        revocations = []

        def write(owner, operation, **values):
            if operation == "settle" and values.get("require_authority", True):
                self.assertEqual(values["settlement"]["state"], "succeeded")
                self.assertIsNotNone(values["expected"].dispatch)
                self.assertEqual(owner.envelope.selected_risk_class, "medium")
                revoked = revoke_permission(
                    home=self.home,
                    storage_provider=self.provider,
                    caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                    capability_name="document.read",
                    risk_class=self.resource_risk_class,
                    command_origin="local.cli",
                )
                self.assertEqual(revoked.status, "revoked")
                revocations.append(owner.envelope.invocation_id)
            return original_write(owner, operation, **values)

        with (
            self.ready_resource() as (_, vault),
            patch.object(oauth._DirectInvocation, "write", write),
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertEqual(len(revocations), 1)
        self.assertEqual(invoked.invocation_state, "outcome_unknown")
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(len(socket.sent), 1)
        self.assertEqual(
            [item.invocation_state for item in self.resource_traces()],
            ["reserved", "dispatch_started", "outcome_unknown"],
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            record = session.direct_resource_invocations.get(revocations[0])
            self.assertEqual(record.settlement["state"], "outcome_unknown")
            self.assertIsNone(record.settlement["response_admission_digest"])

    def prepare_storage_owner(self):
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        owner = SQLiteConnectionOwner(
            self.provider.path,
            expected_identity=self.provider.expected_identity,
            expected_revision=self.provider.expected_revision,
            expected_history=self.provider.expected_history,
        )
        self.addCleanup(owner.close)
        self.provider = replace(self.provider, connection_owner=owner)
        self.reopen = lambda: self.provider


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLDirectResourceTests(
    _WriterFactsContract, SelectedDirectResourceContract, unittest.TestCase
):
    replacement_begin = "BEGIN ISOLATION LEVEL READ COMMITTED"
    setUp = selection_fixture.SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen

    @staticmethod
    def transaction_control_errors():
        from psycopg import Error

        return (Error, TransactionScopeError)

    def prepare_storage_owner(self):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLConnectionOwner

        owner = PostgreSQLConnectionOwner(
            self.provider.destination,
            expected_revision=self.provider.expected_revision,
            expected_history=self.provider.expected_history,
        )
        self.addCleanup(owner.close)
        self.provider = replace(self.provider, connection_owner=owner)
        self.reopen = lambda: self.provider


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "disposable Oracle required")
class OracleDirectResourceTests(
    _WriterFactsContract, SelectedDirectResourceContract, oracle._OracleAuthorizationFixture
):
    replacement_begin = "SET TRANSACTION READ WRITE"
    savepoint_release = None

    def test_cold_resource_final_statement_keeps_exact_default_selector_bind(self):
        import hashlib
        import sys

        from branespace.data_layer.oracle.database.statements import rows

        from .closed_resource_reads import request_for

        with self.ready_resource() as (authorization, _vault):
            publication = self.runtime._publication_metadata
            provider, request = publication.storage_provider, request_for(self)
            seen = []
            code = rows.__code__

            def observe(_code, _offset):
                values = sys._getframe(1).f_locals
                if "resource_default.type_key=:resource_connection_type" in values["statement"]:
                    seen.append(values["parameters"].get("resource_connection_type"))

            monitoring, event = sys.monitoring, sys.monitoring.events.PY_START
            for tool_id in range(6):
                try:
                    monitoring.use_tool_id(tool_id, "branespace.oracle_resource_default_bind")
                except ValueError:
                    continue
                break
            else:
                self.fail("No monitoring tool slot is available for resource bind observation")
            try:
                monitoring.register_callback(tool_id, event, observe)
                monitoring.set_local_events(tool_id, code, event)
                with provider.oauth_resource_session(expected_history=publication.history) as owner:
                    self.assertIsNone(owner._reader)
                    facts = owner.read_current(request)
                    self.assertEqual(facts.current.authorization_id, authorization.authorization_id)
                self.assertEqual(
                    seen, [hashlib.sha256(request.connection_type_id.encode()).digest()]
                )
                self.assertEqual(self.active_storage_leases(provider), 0)
            finally:
                monitoring.set_local_events(tool_id, code, 0)
                monitoring.register_callback(tool_id, event, None)
                monitoring.free_tool_id(tool_id)

    @staticmethod
    def transaction_control_errors():
        from oracledb import Error

        return (Error, TransactionScopeError)


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"), "disposable MySQL required")
class MySQLDirectResourceTests(
    _WriterFactsContract, SelectedDirectResourceContract, mysql._MySQLAuthorizationFixture
):
    replacement_begin = "START TRANSACTION"

    @staticmethod
    def transaction_control_errors():
        from pymysql import Error

        return (Error, TransactionScopeError)

    def prepare_storage_owner(self):
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

        owner = MySQLRuntimeConnections(
            self.provider.destination,
            expected_revision=self.provider.expected_revision,
            expected_history=self.provider.expected_history,
        )
        self.addCleanup(owner.close)
        self.provider = self.storage = replace(self.provider, resources=owner)

    @staticmethod
    def active_storage_leases(provider):
        return provider.resources._owner.state().active


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_SQLSERVER_FIXTURE"), "disposable SQL Server required"
)
class SQLServerDirectResourceTests(
    _WriterFactsContract, SelectedDirectResourceContract, sqlserver._SQLServerAuthorizationFixture
):
    replacement_begin = "BEGIN TRANSACTION"
    savepoint_begin = "SAVE TRANSACTION oauth_resource_writer_probe"
    savepoint_rollback = "ROLLBACK TRANSACTION oauth_resource_writer_probe"
    savepoint_release = None

    @staticmethod
    def commit_replacement_transaction(connection):
        cursor = connection.cursor()
        try:
            cursor.execute("COMMIT TRANSACTION")
        finally:
            cursor.close()

    @staticmethod
    def transaction_control_errors():
        from pyodbc import Error

        return (Error, TransactionScopeError)

    def prepare_storage_owner(self):
        self.assertIsNotNone(self.provider.connections)

    @staticmethod
    def active_storage_leases(provider):
        return provider.connections.state().active
