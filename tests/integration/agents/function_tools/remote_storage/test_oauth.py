"""Real OAuth tool dispatch retains one selected canonical Core history."""

import os
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch

from branespace.app.services.agents.tools.execution.custody import ToolCustodyError
from branespace.app.services.agents.tools.execution.local import ToolInvocationOutcomeUnknown
from branespace.app.services.governance.connections.execution.tools import (
    RemoteToolExecutionUnavailable,
    RemoteToolSettlementUnavailable,
)
from branespace.app.services.governance.connections.lifecycle import storage as provider_selection
from branespace.data_layer.authorization_journal.resource.resource_custody import (
    TOOL_CUSTODY_CLOSED_EVENT,
    OAuthResourceUseUnavailable,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.function_tools.remote_storage import fixture as execution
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
from tests.support.extensions.mcp_gateway import fault_server, reply


class OAuthToolContract(OAuthToolFixture):
    assert_unknown = SelectedRemoteContract.assert_unknown
    revoke_leaf = SelectedRemoteContract.revoke_leaf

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

    def test_committed_dispatch_precedes_credential_release_and_result_settles(self):
        with self.ready_tool():
            read, released = self.vault.read_secret, []

            def checked_read(reference):
                (current,) = self.records()
                self.assertIsNotNone(current.dispatch)
                self.assertIsNone(current.settlement)
                with self.assertRaises(AuthorizationCeremonyConflict):
                    self.check_use()
                released.append(reference)
                return read(reference)

            def behavior(body, headers):
                self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
                self.assertEqual(body["method"], "tools/call")
                return reply(
                    body, {"content": [{"type": "text", "text": "private-selected-result"}]}
                )

            with (
                patch.object(self.vault, "read_secret", side_effect=checked_read),
                fault_server(self.http, behavior) as seen,
            ):
                result = self.invoke()
            self.assertEqual(len(seen), 1)
            self.assertTrue(released)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            (record,) = self.records()
            self.assertEqual(record.move.state, MoveState.COMPLETED)
            self.check_use()
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.tool_invocations.get(record.reservation.payload["invocation_id"]),
                    record,
                )
                durable = repr(session.events.list_events())
                for private in (TOKEN, "private-selected-result", "private-request-marker"):
                    self.assertNotIn(private, durable)

    def test_unknown_remote_result_closes_only_proved_host_custody(self):
        with self.ready_tool():

            def behavior(body, _):
                (current,) = self.records()
                self.assertIsNone(self.closure(current))
                self.assertFalse(self.executor._live._provider_finished)
                with self.assertRaises(AuthorizationCeremonyConflict):
                    self.check_use()
                return reply(
                    body,
                    {"isError": True, "content": [{"type": "text", "text": "synthetic unknown"}]},
                )

            with (
                fault_server(self.http, behavior) as seen,
                self.assertRaises(ToolInvocationOutcomeUnknown),
            ):
                self.invoke()
            self.assertEqual(len(seen), 1)
            current = self.assert_unknown()
            closed = self.closure(current)
            self.assertEqual(closed["receipt_record"]["closure_method"], "provider_call_ended")
            self.check_use()
            self.assertEqual(self.records(), (current,))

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
            with patch.object(
                self.storage.tool_invocations,
                "invalidate_oauth_recipient",
                side_effect=ValueError("synthetic rejection unavailable"),
            ):
                current = self.unknown_response(text=TOKEN)
            self.assertTrue(self.catalog._closed.is_set())
            self.assertIsNone(self.closure(current))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()

    def test_failed_closure_keeps_unknown_and_requires_explicit_proof(self):
        with self.ready_tool():
            store = self.storage.tool_invocations
            with patch.object(
                store,
                "close_credential_custody",
                side_effect=ValueError("synthetic closure unavailable"),
            ):
                current = self.unknown_response()
            self.assertIsNone(self.closure(current))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()
            with (
                self.reopen().session() as session,
                session.transaction() as scope,
                self.assertRaises(OAuthResourceUseUnavailable),
            ):
                session.tool_invocations.close_credential_custody(
                    scope=scope,
                    expected=current,
                    closure_method="provider_call_ended",
                    require_evidence=lambda _: True,
                )
            self.assertIsNone(self.closure(current))
            self.assertEqual(self.records(), (current,))

    def test_lost_dispatch_ack_releases_no_token_and_sends_no_request(self):
        with self.ready_tool():
            transaction, lost = self.storage.transaction, []

            @contextmanager
            def uncertain():
                with transaction() as scope:
                    yield scope
                    rows = self.storage.tool_invocations.list_for_run(self.parents["run_id"])
                    dispatched = rows and rows[0].dispatch is not None
                if dispatched and not lost:
                    lost.append(True)
                    raise TransactionCommitOutcomeUnknownError(
                        "synthetic lost dispatch acknowledgement"
                    )

            with (
                patch.object(self.storage, "transaction", uncertain),
                patch.object(self.vault, "read_secret") as secret,
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
                self.assertRaises(ToolInvocationOutcomeUnknown),
            ):
                self.invoke()
            self.assertEqual(lost, [True])
            self.assertEqual(seen, [])
            secret.assert_not_called()
            self.assert_unknown()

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

    def test_lost_settlement_readback_never_releases_or_replays_result(self):
        with self.ready_tool():
            read, lost = self.journal._read_record, []

            def uncertain(identity, **kwargs):
                record = read(identity, **kwargs)
                if (
                    record is not None
                    and record.settlement is not None
                    and kwargs.get("scope") is None
                    and not lost
                ):
                    lost.append(True)
                    raise ValueError("synthetic lost settlement readback")
                return record

            with (
                patch.object(self.journal, "_read_record", uncertain),
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
                self.assertRaises(RemoteToolSettlementUnavailable),
            ):
                self.invoke()
            self.assertEqual(lost, [True])
            self.assertEqual(len(seen), 1)
            self.assertEqual(self.records()[0].settlement["settlement"], "succeeded")
            with self.assertRaises(ToolCustodyError):
                self.custody.transcript_handle()
            with self.assertRaises(RemoteToolExecutionUnavailable):
                self.invoke()

    def test_closure_requires_exact_scope_record_and_nonconflicting_history(self):
        with self.ready_tool():
            current = self.unknown_response()
            expected = self.closure(current)
            with self.reopen().session() as session, session.transaction() as scope:
                store = session.tool_invocations
                args = dict(
                    scope=scope,
                    expected=current,
                    closure_method="provider_call_ended",
                    require_evidence=lambda value: self.assertEqual(value, current),
                )
                before = session.events.list_events()
                self.assertEqual(store.close_credential_custody(**args), expected)
                self.assertEqual(session.events.list_events(), before)
                with self.assertRaises(OAuthResourceUseUnavailable):
                    store.close_credential_custody(
                        **(args | {"closure_method": "owner_reconciled"})
                    )
                with self.assertRaises(OAuthResourceUseUnavailable):
                    store.close_credential_custody(
                        **(
                            args
                            | {
                                "expected": replace(
                                    current, dispatch_event_id="synthetic-stale-dispatch"
                                )
                            }
                        )
                    )
                with self.reopen().session() as foreign, self.assertRaises(TransactionScopeError):
                    foreign.tool_invocations.close_credential_custody(**args)
            with self.assertRaises(TransactionScopeError):
                self.storage.tool_invocations.close_credential_custody(**args)
            self.assertEqual(self.closure(current), expected)
            self.assertEqual(self.records(), (current,))

    def test_proactive_refresh_precedes_reservation_and_keeps_saved_binding(self):
        with self.ready_tool(expires_in=180, prepare_execution=False):
            previous = self.authorization
            metadata = next(
                value.payload["candidate_metadata"]
                for value in previous.validations
                if value.digest == previous.pointer["validation_fact_digest"]
            )
            actual_ns = time.time_ns
            offset = metadata["expires_at_epoch_ms"] * 1_000_000 - 90_000_000_000 - actual_ns()
            self.assertGreater(offset, 0)

            def now_ns():
                return actual_ns() + offset

            def now_utc(timezone=UTC):
                return datetime.fromtimestamp(now_ns() / 1_000_000_000, timezone)

            journal_type = execution.FunctionToolInvocationJournal

            def journal(**fields):
                return journal_type(
                    **(fields | {"utc_now": lambda: now_utc().replace(microsecond=0)})
                )

            def behavior(body, headers):
                self.assertEqual(headers["Authorization"], "Bearer synthetic-tool-refreshed")
                return reply(
                    body, {"content": [{"type": "text", "text": "selected refreshed result"}]}
                )

            with (
                patch.object(time, "time_ns", side_effect=now_ns),
                patch.object(time, "time", side_effect=lambda: now_ns() / 1_000_000_000),
                patch.object(execution, "datetime", wraps=datetime) as dates,
                patch.object(execution, "FunctionToolInvocationJournal", side_effect=journal),
                self.network(
                    (
                        {
                            "access_token": "synthetic-tool-refreshed",
                            "token_type": "Bearer",
                            "expires_in": 3600,
                        },
                    )
                ),
                fault_server(self.http, behavior) as seen,
            ):
                dates.now.side_effect = now_utc
                self.prepare_execution()
                result = self.invoke()
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(len(seen), 1)
            self.assertEqual(len(self.sockets), 1)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                current = self.authorization_journal(session).get_authorization(
                    previous.pointer["authorization_id"]
                )
            self.assertEqual(current.binding, previous.binding)
            self.assertEqual(
                current.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1
            )
            self.assertEqual(
                self.records()[0].reservation.payload["oauth_fences"]["credential_revision"],
                current.pointer["bundle_revision"],
            )

    def test_captured_provider_survives_ambient_selection_change(self):
        with self.ready_tool():
            with (
                patch.object(
                    provider_selection,
                    "select_core_storage",
                    side_effect=ValueError("synthetic ambient change"),
                ) as ambient,
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            ):
                result = self.invoke()
            ambient.assert_not_called()
            self.assertEqual(len(seen), 1)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(self.records()[0].settlement["settlement"], "succeeded")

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
            transaction, lost = self.storage.transaction, []

            @contextmanager
            def uncertain():
                with transaction() as scope:
                    yield scope
                    closed = any(
                        event.event_type == TOOL_CUSTODY_CLOSED_EVENT
                        for event in self.storage.events.list_events()
                    )
                if closed and not lost:
                    lost.append(True)
                    raise TransactionCommitOutcomeUnknownError(
                        "synthetic lost closure acknowledgement"
                    )

            with patch.object(self.storage, "transaction", uncertain):
                current = self.unknown_response()
            self.assertEqual(lost, [True])
            self.assertIsNotNone(self.closure(current))
            self.check_use()
            self.assertEqual(self.records(), (current,))


class SQLiteOAuthToolTests(OAuthToolContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLOAuthToolTests(OAuthToolContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
