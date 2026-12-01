"""Direct preparation, protected-resource dispatch and canonical trace readback."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier
from unittest.mock import patch

from branespace.app.runtime.storage import selection
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.authorizations.custody import credentials
from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
    disconnect_oauth_authorization,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.governance.capabilities.invocation_traces.commands import (
    trace_capability_provider_invocation_result,
)
from branespace.data_layer.common.authorization_journal.resource.closed import (
    LogicalResourceReadOwner,
)
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.connections.oauth._authorization.direct_commands import (
    DispatchDirectResource,
    ReserveDirectResource,
)
from tests.contract.authorization.ceremonies.test_direct_resource_invocations import records
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import TOKEN
from tests.integration.extensions.authorization.direct_storage.fixture import DirectOAuthFixture
from tests.integration.extensions.authorization.registration_storage.fixture import storage


class DirectOAuthContract(DirectOAuthFixture):
    def test_public_trace_pages_filter_before_limit_and_retain_invalid_entries(self):
        base, _, _ = records()
        trace_args = dict(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            actor_id=base["caller_plugin_id"],
        )
        with self.provider.session() as storage, storage.transaction():
            first = storage.events.append(**trace_args, payload=base)
            storage.events.append(
                event_type="fixture.unrelated", source="fixture", actor_id=None, payload={}
            )
            invalid = storage.events.append(
                **trace_args, payload={"private_detail": "synthetic undisclosed detail"}
            )
            last = storage.events.append(**trace_args, payload=base | {"invocation_id": "last"})
        page = list_capability_invocation_traces(
            home=self.home, storage_provider=self.reopen(), limit=2
        )
        self.assertIsNone(page.database_error)
        self.assertEqual(page.returned_count, 2)
        self.assertEqual([trace.event_id for trace in page.traces], [first.id])
        self.assertEqual([trace.event_id for trace in page.invalid_traces], [invalid.id])
        self.assertNotIn("synthetic undisclosed detail", repr(page))
        next_page = list_capability_invocation_traces(
            home=self.home, storage_provider=self.reopen(), limit=2, after_sequence=invalid.sequence
        )
        self.assertIsNone(next_page.database_error)
        self.assertEqual(next_page.returned_count, 1)
        self.assertEqual([trace.event_id for trace in next_page.traces], [last.id])

    def read_direct(self, prepared):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertNotIn(TOKEN, repr(reader.events.list_events()))
            return reader.direct_resource_invocations.get(prepared.request_envelope.invocation_id)

    def assert_not_replayed(self, prepared, seen, expected_count):
        before = self.read_direct(prepared)
        self.assertEqual(self.invoke(prepared).invocation_state, "unavailable")
        self.assertEqual(self.invoke(replace(prepared)).invocation_state, "unavailable")
        self.assertEqual(self.read_direct(prepared), before)
        self.assertEqual(len(seen), expected_count)

    def test_public_direct_call_reopens_exact_trace_without_duplicate_publication(self):
        with self.ready(), self.recipient() as seen:
            prepared = self.prepare()
            self.assertEqual(prepared.preparation.preparation_state, "ready")
            select_storage = self.enterContext(
                patch.object(
                    selection, "select_core_storage", side_effect=AssertionError("reselected")
                )
            )
            result = self.invoke(prepared)
            self.assertEqual(result.invocation_state, "succeeded", result.invocation_reason)
            self.assertEqual(seen, [dict(path="/mcp", authorization="Bearer " + TOKEN)])
            self.assertEqual(result.response_envelope.data["text"], "selected direct OAuth result")
            self.assertNotIn(TOKEN, repr(result.response_envelope))
            traces = list_capability_invocation_traces(
                home=self.home, storage_provider=self.reopen()
            )
            self.assertIsNone(traces.database_error)
            self.assertEqual(traces.invalid_trace_count, 0)
            self.assertEqual(
                [entry.invocation_state for entry in traces.traces],
                ["reserved", "dispatch_started", "succeeded"],
            )
            traced = trace_capability_provider_invocation_result(result)
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(traced.trace_event_id, traces.traces[-1].event_id)
            self.assertEqual(
                list_capability_invocation_traces(home=self.home, storage_provider=self.reopen()),
                traces,
            )
            self.assert_not_replayed(prepared, seen, 1)
            select_storage.assert_not_called()

    def test_concurrent_claims_of_one_preparation_send_only_one_request(self):
        with self.ready(), self.recipient() as seen:
            prepared = self.prepare()
            barrier = Barrier(2)

            def invoke_once():
                barrier.wait(timeout=10)
                return self.invoke(prepared)

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [
                    future.result(timeout=60)
                    for future in (pool.submit(invoke_once), pool.submit(invoke_once))
                ]
            self.assertEqual(
                sorted(r.invocation_state for r in results), ["succeeded", "unavailable"]
            )
            self.assertEqual(self.read_direct(prepared).settlement["state"], "succeeded")
            self.assertEqual(len(seen), 1)

    def test_disabled_provider_prevents_credential_release_and_request(self):
        with self.ready(), self.recipient() as seen:
            prepared = self.prepare()
            disable_plugin(
                home=self.home,
                plugin_id=self.caller,
                plugin_source_roots=self.roots,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            with patch.object(self.vault, "read_secret") as secret:
                result = self.invoke(prepared)
            self.assertNotEqual(result.invocation_state, "succeeded")
            secret.assert_not_called()
            self.assertEqual(seen, [])
            self.assertIsNone(self.read_direct(prepared))

    def test_refresh_dispatches_new_credential_with_same_binding(self):
        with self.ready(expires_in=110), self.recipient() as seen:
            before = self.inspect()
            renewed = "synthetic-direct-renewed-access"
            with self.network(
                (
                    dict(
                        access_token=renewed,
                        refresh_token="synthetic-direct-renewed-refresh",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ):
                prepared = self.prepare()
                result = self.invoke(prepared)
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(seen, [dict(path="/mcp", authorization="Bearer " + renewed)])
            after = self.inspect()
            self.assertEqual(after.binding, before.binding)
            self.assertEqual(
                after.pointer["bundle_revision"], before.pointer["bundle_revision"] + 1
            )
            self.assertEqual(
                self.read_direct(prepared).reservation.payload["oauth_fences"][
                    "credential_revision"
                ],
                after.pointer["bundle_revision"],
            )
            self.assertNotIn(renewed, repr(result))
            self.assert_not_replayed(prepared, seen, 1)

    def test_unknown_refresh_starts_no_resource_request_or_reservation(self):
        with self.ready(expires_in=110), self.recipient() as seen:
            before = self.inspect()
            with self.network(({"access_token": "incomplete.synthetic.rotation"},)):
                prepared = self.prepare()
                result = self.invoke(prepared)
            self.assertNotEqual(result.invocation_state, "succeeded")
            after = self.inspect()
            self.assertEqual(after.lifecycle.state, "outcome_unknown")
            self.assertEqual(after.pointer, before.pointer)
            self.assertTrue(after.lease.unresolved)
            self.assertIsNone(self.read_direct(prepared))
            self.assertEqual(seen, [])
            self.assert_not_replayed(prepared, seen, 0)

    def reject_response(self, *, text, document_id="selected-direct-document", diagnostic=None):
        body = json.dumps(
            dict(schema_version=1, text=text, private_trace="private detail")
        ).encode()
        with self.ready(), self.recipient(body=body) as seen:
            prepared = self.prepare(document_id=document_id)
            result = self.invoke(prepared)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response_envelope)
            current = self.read_direct(prepared)
            self.assertIsNotNone(current.dispatch)
            self.assertEqual(current.settlement["state"], "outcome_unknown")
            self.assertEqual(current.settlement["diagnostic_code"], diagnostic)
            self.assertEqual(
                trace_capability_provider_invocation_result(result).trace_event_id,
                current.events[-1].id,
            )
            self.assertNotIn(TOKEN, repr(result))
            self.assert_not_replayed(prepared, seen, 1)

    def test_raw_credential_reflection_never_reaches_caller(self):
        self.reject_response(text=TOKEN, diagnostic="credential_reflection_blocked")

    def test_normalized_credential_reflection_never_reaches_caller(self):
        self.reject_response(
            text=TOKEN[::-1], document_id="reverse", diagnostic="credential_reflection_blocked"
        )

    def test_missing_raw_admission_preserves_unknown_effect(self):
        self.reject_response(text="unadmitted result", document_id="missing_admission")

    @contextmanager
    def lose_first_committed_readback(self, matches):
        read_current = LogicalResourceReadOwner.read_current
        lost = []

        def read(owner, request):
            observation = read_current(owner, request)
            current = observation.invocation
            if current is not None and matches(current) and not lost:
                lost.append(current)
                raise ValueError("synthetic lost committed readback")
            return observation

        with patch.object(LogicalResourceReadOwner, "read_current", read):
            yield lost

    def test_lost_dispatch_readback_sends_no_credential_and_never_retries(self):
        with self.ready(), self.recipient() as seen:
            prepared = self.prepare()
            with (
                self.lose_first_committed_readback(
                    lambda record: record.dispatch is not None and record.settlement is None
                ) as lost,
                patch.object(self.vault, "read_secret") as secret,
            ):
                result = self.invoke(prepared)
            self.assertEqual(len(lost), 1)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            secret.assert_not_called()
            current = self.read_direct(prepared)
            self.assertIsNotNone(current.dispatch)
            self.assertEqual(current.settlement["state"], "outcome_unknown")
            self.assert_not_replayed(prepared, seen, 0)

    def test_unknown_dispatch_commit_does_not_start_another_writer_or_disclose_credentials(self):
        with self.ready(), self.recipient() as seen:
            prepared = self.prepare()
            execute = LogicalResourceReadOwner.execute_command
            writes = []

            def uncertain(owner, command, *, environment):
                writes.append(type(command))
                result = execute(owner, command, environment=environment)
                if type(command) is DispatchDirectResource:
                    raise TransactionCommitOutcomeUnknownError(
                        "synthetic uncertain dispatch writer"
                    )
                return result

            with (
                patch.object(LogicalResourceReadOwner, "execute_command", uncertain),
                patch.object(self.vault, "read_secret") as secret,
            ):
                result = self.invoke(prepared)
            self.assertEqual(writes, [ReserveDirectResource, DispatchDirectResource])
            self.assertEqual(result.invocation_state, "outcome_unknown")
            secret.assert_not_called()
            current = self.read_direct(prepared)
            self.assertIsNotNone(current.dispatch)
            self.assertIsNone(current.settlement)
            self.assertEqual(len(current.events), 2)
            self.assertEqual(
                trace_capability_provider_invocation_result(result).trace_state, "failed"
            )
            self.assert_not_replayed(prepared, seen, 0)

    def test_lost_settlement_readback_withholds_result_and_prevents_conflicting_trace(self):
        with self.ready(), self.recipient() as seen:
            prepared = self.prepare()
            with self.lose_first_committed_readback(
                lambda record: record.settlement is not None
            ) as lost:
                result = self.invoke(prepared)
            self.assertEqual(len(lost), 1)
            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response_envelope)
            current = self.read_direct(prepared)
            self.assertEqual(current.settlement["state"], "succeeded")
            self.assertEqual(
                trace_capability_provider_invocation_result(result).trace_state, "failed"
            )
            self.assert_not_replayed(prepared, seen, 1)

    def test_disconnect_after_dispatch_keeps_exact_custody_until_known_completion(self):
        with self.ready(), self.recipient() as seen:
            prepared = self.prepare()
            execute = LogicalResourceReadOwner.execute_command
            requested = []

            def disconnect_after_dispatch(owner, command, *, environment):
                dispatched = execute(owner, command, environment=environment)
                if type(command) is not DispatchDirectResource:
                    return dispatched
                with patch.object(
                    credentials, "default_secret_vault_registry", return_value=self.vault
                ):
                    pending = disconnect_oauth_authorization(
                        home=self.home,
                        connection_id=self.connection.connection_id,
                        storage_provider=self.reopen(),
                    )
                self.assertTrue(pending.disconnect_requested)
                self.assertIsNone(pending.disconnects[-1].retirement)
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    reader.direct_resource_invocations.require_oauth_fence(dispatched.reservation)
                    with self.assertRaises(OAuthResourceUseUnavailable):
                        reader.direct_resource_invocations.prepare_oauth_fences(
                            {
                                key: value
                                for key, value in dispatched.reservation.payload.items()
                                if key != "oauth_fences"
                            }
                        )
                requested.append(pending.disconnects[-1].request)
                return dispatched

            with patch.object(
                LogicalResourceReadOwner, "execute_command", disconnect_after_dispatch
            ):
                result = self.invoke(prepared)
            self.assertEqual(len(requested), 1)
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(len(seen), 1)
            current = self.read_direct(prepared)
            self.assertIsNotNone(current.dispatch)
            self.assertEqual(current.settlement["state"], "succeeded")
            self.assertTrue(self.inspect().disconnect_requested)
            self.assert_not_replayed(prepared, seen, 1)
            with patch.object(
                credentials, "default_secret_vault_registry", return_value=self.vault
            ):
                completed = disconnect_oauth_authorization(
                    home=self.home,
                    connection_id=self.connection.connection_id,
                    storage_provider=self.reopen(),
                )
            self.assertEqual(completed.lifecycle.state, "disconnected")
            self.assertEqual(completed.disconnects[-1].request, requested[0])
            self.assertEqual(self.vault.values, {})


class SQLiteDirectOAuthTests(DirectOAuthContract, unittest.TestCase):
    setUp = DirectOAuthFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLDirectOAuthTests(DirectOAuthContract, unittest.TestCase):
    setUp = DirectOAuthFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
