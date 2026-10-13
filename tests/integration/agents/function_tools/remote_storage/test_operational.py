"""Retained selected MCP outcomes through the authenticated operational surface."""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.agents.tools.execution.local import ToolInvocationOutcomeUnknown
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.connections.execution.tools import (
    RemoteToolSettlementUnavailable,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.operational_failures.commands import service_for_session
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
)
from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.remote_storage.fixture import RemoteExecutionFixture
from tests.integration.substrate.operational.test_http_operational import (
    AUTHORIZATION,
    STATUS,
    _client,
)
from tests.support.extensions.mcp_gateway import fault_server, reply


class SelectedOperationalContract(RemoteExecutionFixture):
    def arrange_operation(self):
        self.arrange()
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.prepare_execution()

    def unknown(self):
        self.arrange_operation()
        with (
            fault_server(
                self.http,
                lambda body, _: reply(
                    body,
                    {
                        "isError": True,
                        "content": [{"type": "text", "text": "private-service-error"}],
                    },
                ),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(seen), 1)
        return self.records()[0]

    def lost_ack(self):
        self.arrange_operation()
        read = self.journal._read_record
        lost = []

        def fail_readback(identity, **kwargs):
            record = read(identity, **kwargs)
            if record.settlement is not None and kwargs.get("scope") is None and not lost:
                lost.append(True)
                raise RuntimeError("synthetic lost readback")
            return record

        with (
            patch.object(self.journal, "_read_record", fail_readback),
            fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(RemoteToolSettlementUnavailable),
        ):
            self.invoke()
        self.assertEqual(lost, [True])
        self.assertEqual(len(seen), 1)
        self.assertIsNotNone(self.records()[0].settlement)
        return self.records()[0]

    def failure(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.operational_failures.list_active()[0]

    def recovery_command(self, failure):
        return dict(
            failure_id=failure.failure_id,
            expected_revision=failure.revision,
            action_id="check_request_outcome",
            request_id=str(uuid4()),
        )

    def assert_no_effects(self):
        blocked = self.enterContext(
            patch.object(self.http, "_open_connection", side_effect=AssertionError("replayed MCP"))
        )
        self.addCleanup(blocked.assert_not_called)

    def endpoint(self):
        return AppOperationalEndpoint(
            app_home=self.home,
            mounted_runtime=self.mounted,
            plugin_source_roots=(self.root,),
            storage_provider=self.reopen(),
        )

    def test_unknown_restart_http_inspection_and_duplicate_never_replay(self):
        original = self.unknown()
        self.assert_no_effects()
        endpoint = self.endpoint()
        client = _client(endpoint)
        self.addCleanup(client.close)
        response = client.get(STATUS, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["mode"], "alternate")
        (failure,) = response.json()["failures"]
        self.assertEqual(failure["status"], "outcome_unknown")
        self.assertTrue(failure["actions"][0]["available"])
        path = "/api/v1/operational-failures/" + failure["id"]
        command = dict(
            action_id="check_request_outcome",
            expected_revision=failure["revision"],
            request_id=str(uuid4()),
        )
        with patch.object(endpoint.recovery, "_execute", wraps=endpoint.recovery._execute) as run:
            first = client.post(path + "/actions", headers=AUTHORIZATION, json=command)
            again = client.post(path + "/actions", headers=AUTHORIZATION, json=command)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(again.json(), first.json())
        self.assertEqual(run.call_count, 1)
        self.assertFalse(first.json()["resolved"])
        self.assertEqual(first.json()["failure"]["status"], "outcome_unknown")
        history = client.get(path + "/history", headers=AUTHORIZATION)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(
            [item["kind"] for item in history.json()["items"]],
            ["observed", "recovery_requested", "recovery_result"],
        )
        self.assertEqual(self.records(), (original,))
        for text in (response.text, first.text, history.text):
            self.assertNotIn("private-service-error", text)
            self.assertNotIn("private-request-marker", text)
        self.assertEqual(self.endpoint().status()["unresolved_count"], 1)

    def test_startup_publishes_missing_observation_once_from_canonical_dispatch(self):
        with patch("branespace.app.services.operational_failures.uncertainty.report_unknown_tool"):
            original = self.unknown()
        self.assert_no_effects()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.operational_failures.active_count(), 0)
        endpoint = self.endpoint()
        failure = self.failure()
        before = endpoint.history(failure_id=failure.failure_id)
        self.assertEqual([item["kind"] for item in before["items"]], ["observed"])
        for _ in range(2):
            self.assertEqual(self.endpoint().status()["unresolved_count"], 1)
            self.assertEqual(endpoint.history(failure_id=failure.failure_id), before)
        self.assertEqual(self.records(), (original,))

    def test_lost_ack_resolves_only_from_retained_settlement_without_replay(self):
        original = self.lost_ack()
        self.assert_no_effects()
        endpoint = self.endpoint()
        self.assertEqual(endpoint.status()["unresolved_count"], 1)
        command = self.recovery_command(self.failure())
        first = endpoint.recover(**command)
        self.assertTrue(first["resolved"])
        self.assertIsNotNone(first["resolution_event_id"])
        self.assertEqual(endpoint.recover(**command), first)
        self.assertEqual(self.endpoint().status()["mode"], "normal")
        self.assertEqual(self.records(), (original,))

    def retained_recovery(self, *, unknown):
        original = self.lost_ack()
        self.assert_no_effects()
        failure = self.failure()
        command = self.recovery_command(failure)
        with self.reopen().session() as session:
            service, transactions, _ = service_for_session(session, expected_history=self.history)
            with transactions.transaction() as scope:
                service.request_recovery(
                    **command, operation_id=failure.actions[0].target_id, scope=scope
                )
                if unknown:
                    service.record_recovery_result(
                        request_id=command["request_id"],
                        status="outcome_unknown",
                        evidence=failure.evidence,
                        scope=scope,
                    )
        endpoint = self.endpoint()
        with patch.object(endpoint.recovery, "_execute") as execute:
            first = endpoint.recover(**command)
            self.assertEqual(endpoint.recover(**command), first)
        execute.assert_not_called()
        self.assertTrue(first["resolved"])
        self.assertEqual(self.records(), (original,))

    def test_pending_recovery_inspects_same_request_without_reexecution(self):
        self.retained_recovery(unknown=False)

    def test_unknown_recovery_inspects_same_request_without_reexecution(self):
        self.retained_recovery(unknown=True)

    def test_new_observation_between_inspection_and_write_cannot_be_cleared(self):
        original = self.lost_ack()
        self.assert_no_effects()
        endpoint = self.endpoint()
        failure = self.failure()
        execute = endpoint.recovery._execute

        def interleave(*args):
            result = execute(*args)
            with self.reopen().session() as session:
                service, tx, _ = service_for_session(session, expected_history=self.history)
                with tx.transaction() as scope:
                    service.observe_failure(
                        replace(
                            failure.observation,
                            evidence=failure.evidence + (FailureEvidence("object", "later-proof"),),
                        ),
                        scope=scope,
                    )
            return result

        with patch.object(endpoint.recovery, "_execute", side_effect=interleave):
            result = endpoint.recover(**self.recovery_command(failure))
        self.assertFalse(result["resolved"])
        self.assertGreater(result["failure"]["revision"], failure.revision)
        self.assertEqual(self.records(), (original,))

    def test_foreign_runtime_history_withholds_action_and_recovery(self):
        self.lost_ack()
        self.assert_no_effects()
        runtime = self.mounted.loading_result
        publication = runtime._publication_metadata
        foreign = replace(
            publication.history,
            identity=replace(publication.history.identity, store_id=str(uuid4())),
        )
        object.__setattr__(runtime, "_publication_metadata", replace(publication, history=foreign))
        self.addCleanup(object.__setattr__, runtime, "_publication_metadata", publication)
        endpoint = self.endpoint()
        self.assertFalse(endpoint.status()["failures"][0]["actions"][0]["available"])
        with patch.object(endpoint.recovery, "_execute") as execute:
            result = endpoint.recover(**self.recovery_command(self.failure()))
        execute.assert_not_called()
        self.assertFalse(result["resolved"])

    def test_disable_after_inspection_withholds_resolution(self):
        self.lost_ack()
        self.assert_no_effects()
        endpoint = self.endpoint()
        failure = self.failure()
        execute = endpoint.recovery._execute

        def interleave(*args):
            result = execute(*args)
            disable_plugin(
                home=self.home,
                plugin_id=failure.plugin_id,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            return result

        with patch.object(endpoint.recovery, "_execute", side_effect=interleave):
            result = endpoint.recover(**self.recovery_command(failure))
        self.assertFalse(result["resolved"])
        self.assertEqual(endpoint.status()["unresolved_count"], 1)


class SQLiteOperationalTests(SelectedOperationalContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLOperationalTests(SelectedOperationalContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_missing_personal_owner_cannot_open_global_operational_view(self):
        client = _client(self.endpoint())
        self.addCleanup(client.close)
        response = client.get(STATUS, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.local_identity.read())

    def test_missing_query_receipt_keeps_failure_unresolved(self):
        with self.reopen().session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            service, _, _ = service_for_session(session)
            failure = service.observe_failure(
                FailureObservation(
                    problem_key="query:missing-receipt",
                    plugin_id="synthetic.query",
                    operation="relevance.query",
                    scope_id="synthetic.scope",
                    diagnostic_code="response_invalid",
                    evidence=(FailureEvidence("object", "capability-invocation:" + str(uuid4())),),
                    outcome="failed",
                ),
                scope=scope,
            )
        endpoint = self.endpoint()
        with _client(endpoint) as client:
            response = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["unresolved_count"], 1)
            self.assertEqual(response.json()["failures"][0]["status"], "unresolved")
        self.assertEqual(len(endpoint.history(failure_id=failure.failure_id)["items"]), 1)

    def test_history_change_after_inspection_keeps_request_pending_and_old_endpoint_closed(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        self.lost_ack()
        self.assert_no_effects()
        endpoint = self.endpoint()
        failure = self.failure()
        execute = endpoint.recovery._execute
        enrolled = []

        def interleave(*args):
            result = execute(*args)
            # Operator-level enrollment in this disposable fixture advances the
            # canonical admission while the application holds no transaction.
            with open_connection(self.destination) as connection:
                transactions = PostgreSQLUnitOfWork(connection)
                with transactions.transaction() as scope:
                    enrolled.append(
                        PostgreSQLHistoryStore(connection, transactions).enroll_anchor(
                            CoreAnchorEnrollment(self.history.identity, str(uuid4()), "e" * 64),
                            scope=scope,
                        )
                    )
            return result

        command = self.recovery_command(failure)
        with (
            patch.object(endpoint.recovery, "_execute", side_effect=interleave),
            _client(endpoint) as client,
        ):
            response = client.post(
                "/api/v1/operational-failures/" + command.pop("failure_id") + "/actions",
                headers=AUTHORIZATION,
                json=command,
            )
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(client.get(STATUS, headers=AUTHORIZATION).status_code, 503)
        self.assertEqual(len(enrolled), 1)
        admitted = replace(self.reopen(), expected_history=enrolled[0])
        with admitted.session(readonly=True) as reader, reader.read_snapshot():
            current = reader.operational_failures.get(failure.failure_id)
        self.assertTrue(current.active)
        self.assertEqual(current.last_request.status, "pending")
