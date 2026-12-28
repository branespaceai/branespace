"""Real OAuth tool dispatch retains one selected canonical Core history."""

import os
import sys
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.tools.execution.local import ToolInvocationOutcomeUnknown
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import (
    TOKEN,
    OAuthToolFixture,
)
from tests.integration.agents.function_tools.remote_storage.test_execution import (
    SelectedRemoteContract,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class OAuthToolContract(OAuthToolFixture):
    assert_unknown = SelectedRemoteContract.assert_unknown
    revoke_leaf = SelectedRemoteContract.revoke_leaf

    @contextmanager
    def fail_custody_write(self, *, operation, method):
        transaction, injected = self.journal._transaction, []

        @contextmanager
        def failing_writer(current_operation="tool_invocation"):
            with transaction(current_operation) as phase:
                if current_operation != operation:
                    yield phase
                    return

                def unavailable(**values):
                    # Fault the public repository actually reached by this
                    # admitted writer, after its original host evidence passes.
                    self.assertIs(values["scope"], phase.scope)
                    phase.require(scope=values["scope"])
                    self.assertIsNone(values["require_evidence"](values["expected"]))
                    injected.append(values["expected"].reservation.payload["invocation_id"])
                    raise ValueError("synthetic custody write unavailable")

                with patch.object(phase.session.tool_invocations, method, side_effect=unavailable):
                    yield phase

        with patch.object(self.journal, "_transaction", failing_writer):
            yield injected

    def closure(self, record):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.tool_invocations.inspect_credential_custody_closure(
                record.reservation.payload["invocation_id"], required=False
            )

    def unknown_response(self, *, text=None):
        response = {"content": [{"type": "text", "text": text or "synthetic remote error"}]}
        if text is None:
            response["isError"] = True
        with (
            fault_server(self.http, lambda body, _: reply(body, response)) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(seen), 1)
        return self.assert_unknown()

    def test_reflection_rejects_recipient_and_retains_unknown_custody(self):
        with self.ready_tool():
            current = self.unknown_response(text=TOKEN)
            self.assertIsNone(self.closure(current))
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                rejected = session.tool_invocations.inspect_oauth_recipient_rejection(
                    current.reservation.payload["invocation_id"]
                )
                self.assertEqual(
                    rejected["invocation_id"], current.reservation.payload["invocation_id"]
                )
                self.assertNotIn(TOKEN, repr(session.events.list_events()))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()

    def test_failed_reflection_write_never_exposes_result_or_releases_the_fence(self):
        with self.ready_tool():
            with self.fail_custody_write(
                operation="remote_tool_recipient_rejection",
                method="invalidate_oauth_recipient",
            ) as injected:
                current = self.unknown_response(text=TOKEN)
            self.assertEqual(injected, [current.reservation.payload["invocation_id"]])
            self.assertTrue(self.catalog._closed.is_set())
            self.assertIsNone(self.closure(current))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()

    def test_revocation_after_dispatch_prevents_credential_release(self):
        with self.ready_tool():
            mark = self.executor._mark

            def revoked(context):
                result = mark(context)
                self.revoke_leaf()
                return result

            with (
                patch.object(self.executor, "_mark", revoked),
                patch.object(self.vault, "read_secret") as secret,
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
                self.assertRaises(ToolInvocationOutcomeUnknown),
            ):
                self.invoke()
            self.assertEqual(seen, [])
            secret.assert_not_called()
            self.assert_unknown()

    def test_custody_receipt_read_owns_one_coherent_snapshot(self):
        with self.ready_tool():
            current = self.unknown_response()
            with self.reopen().session(readonly=True) as session:
                original, observed = type(session.tool_invocations).get, []

                def coherent(store, identity):
                    session.require_coherent_read()
                    observed.append(identity)
                    return original(store, identity)

                with patch.object(type(session.tool_invocations), "get", coherent):
                    receipt = session.tool_invocations.inspect_credential_custody_closure(
                        current.reservation.payload["invocation_id"]
                    )
                self.assertEqual(
                    receipt["invocation_id"], current.reservation.payload["invocation_id"]
                )
                self.assertEqual(observed, [current.reservation.payload["invocation_id"]])
                with self.assertRaises(TransactionScopeError):
                    session.require_coherent_read()

    def test_lost_closure_ack_preserves_canonical_proof_without_replaying_effect(self):
        with self.ready_tool():
            storage_type = type(self.run_storage)
            write, reached, injected = storage_type.write, [], []
            failure = TransactionCommitOutcomeUnknownError("synthetic lost closure acknowledgement")

            @contextmanager
            def uncertain(owner, operation):
                with write(owner, operation) as phase:
                    yield phase
                if owner is self.run_storage and operation == "remote_tool_credential_closure":
                    reached.append(operation)
                    injected.append(failure)
                    raise failure

            response = {
                "content": [{"type": "text", "text": "synthetic remote error"}],
                "isError": True,
            }
            with (
                patch.object(storage_type, "write", uncertain),
                fault_server(self.http, lambda body, _: reply(body, response)) as seen,
            ):
                with self.assertRaises(ToolInvocationOutcomeUnknown):
                    self.invoke()
                current = self.assert_unknown()
                self.assertEqual(reached, ["remote_tool_credential_closure"])
                self.assertEqual(injected, [failure])
                self.assertEqual(len(seen), 1)
            closure = self.closure(current)
            self.assertIsNotNone(closure)
            self.assertEqual(closure["invocation_id"], current.reservation.payload["invocation_id"])
            self.check_use()
            self.assertEqual(self.records(), (current,))

    def test_unknown_invocation_borrows_run_owner_and_discards_before_custody_recovery(self):
        with self.ready_tool():
            observed = self.enterContext(
                PreparationObservations(
                    provider=self.run_storage.provider,
                    history=self.run_storage.history,
                    require_local=self.profile._require_configuration_identity,
                )
            )
            with self.run_storage.observe_prompt(observed):
                self.gate._prompt_observations = observed
                try:
                    current = self.unknown_response()
                    self.assertIsNotNone(self.closure(current))
                    self.assertIs(self.gate._prompt_observations, observed)
                    self.assertIs(self.run_storage._prompt_observations, observed)
                    observed.require_open()
                    self.assertGreater(observed._discard_revision, 0)
                finally:
                    self.gate._prompt_observations = None
            self.assertIsNone(self.run_storage._prompt_observations)
            observed.require_open()


class SQLiteOAuthToolTests(OAuthToolContract, unittest.TestCase):
    def _assert_fixed_invocation_proof_acquisition(self, replacement=None):
        from contextlib import nullcontext

        from branespace.data_layer.common.transactions import observations
        from branespace.data_layer.common.transactions.canonical_commands import (
            FixedPromptObservation,
        )
        from branespace.data_layer.sqlite.agents.conversation_turns import composition

        constructor = FixedPromptObservation.__init__.__code__
        batch = observations._PROMPT_READ_SET_IMPLEMENTATION.__code__
        individual = composition._PROMPT_READ_OBSERVER.__code__
        active, eligible = {}, []

        def observe(frame, event, _):
            if frame.f_code is constructor:
                if event == "call":
                    active[id(frame)] = {"batch": 0, "individual": 0}
                elif event == "return":
                    counts = active.pop(id(frame))
                    if frame.f_locals["self"].proofs:
                        eligible.append(counts)
            elif event == "call" and frame.f_code in (batch, individual):
                parent = frame.f_back
                while parent is not None and parent.f_code is not constructor:
                    parent = parent.f_back
                if parent is not None:
                    active[id(parent)]["batch" if frame.f_code is batch else "individual"] += 1

        target, attribute = (
            (composition.SQLiteConversationSession, "_observe_prompt_read_set")
            if replacement == "native"
            else (observations, "observe_prompt_read_set")
        )
        substituted = (
            nullcontext()
            if replacement is None
            else patch.object(
                target, attribute, side_effect=AssertionError("Substituted batch must not run.")
            )
        )
        with (
            self.ready_tool(),
            substituted as supplied,
            fault_server(
                self.http,
                lambda body, _: reply(
                    body,
                    {
                        "content": [{"type": "text", "text": "local fixture result"}],
                    },
                ),
            ) as seen,
        ):
            self.assertIsNone(sys.getprofile())
            sys.setprofile(observe)
            try:
                result = self.invoke()
            finally:
                sys.setprofile(None)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(len(seen), 1)
            if supplied is not None:
                supplied.assert_not_called()
        self.assertTrue(eligible)
        expected = (
            {"batch": 1, "individual": 0} if replacement is None else {"batch": 0, "individual": 2}
        )
        self.assertTrue(all(counts == expected for counts in eligible), eligible)

    def test_fixed_invocation_uses_individual_proofs_for_replaced_native_batch(self):
        self._assert_fixed_invocation_proof_acquisition("native")

    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


class NativeOAuthToolContract(OAuthToolContract):
    """Native adapters use the same selected-owner fault seams as SQLite."""


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLOAuthToolTests(NativeOAuthToolContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class MySQLOAuthToolTests(NativeOAuthToolContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture
    dialect = "mysql"
    setUp = SelectionFixture.native_setup


class OracleOAuthToolTests(NativeOAuthToolContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture
    dialect = "oracle"
    setUp = SelectionFixture.native_setup

    def test_custody_receipt_read_owns_one_coherent_snapshot(self):
        with self.ready_tool():
            current = self.unknown_response()
            invocation_id = current.reservation.payload["invocation_id"]
            retired = []
            with (
                self.assertRaisesRegex(
                    TransactionScopeError, r"\AOracle storage cleanup is unconfirmed\.\Z"
                ),
                self.reopen().session(readonly=True) as session,
            ):
                original, observed = type(session.tool_invocations).get, []

                def coherent(store, identity):
                    session.require_coherent_read()
                    observed.append(identity)
                    return original(store, identity)

                with patch.object(type(session.tool_invocations), "get", coherent):
                    receipt = session.tool_invocations.inspect_credential_custody_closure(
                        invocation_id
                    )
                self.assertEqual(receipt["invocation_id"], invocation_id)
                self.assertEqual(observed, [invocation_id])
                self.assertFalse(session.transactions._reading)
                self.assertFalse(session.transactions._observation_retired)
                # Deliberate access outside the closed snapshot retires this
                # Oracle participant; its selected owner must discard the lease.
                with self.assertRaisesRegex(
                    TransactionScopeError, r"\AAn owned Oracle snapshot is required\.\Z"
                ):
                    session.require_coherent_read()
                self.assertTrue(session.transactions._observation_retired)
                retired.append(invocation_id)
            self.assertEqual(retired, [invocation_id])
            self.assertEqual(self.records(), (current,))


class SQLServerOAuthToolTests(NativeOAuthToolContract, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture
    dialect = "sqlserver"
    setUp = SelectionFixture.native_setup
