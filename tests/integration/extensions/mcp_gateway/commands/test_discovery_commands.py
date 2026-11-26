"""Discovery command retries inspect the one durably reserved invocation."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.connections.catalog.credentials import (
    RemoteCatalogOAuthRecoveryRequired,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryConflict,
    RemoteCatalogDiscoveryOutcomeUnknown,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyRecordState
from branespace.kernel.domain.tools.remote.operations import CATALOG_EVENTS
from tests.integration.extensions.mcp_gateway.catalog import test_catalog_discovery as fixture
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import fault_server, reply, tool


class CatalogDiscoveryCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.CatalogDiscoveryTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixture.CatalogDiscoveryTests.tearDownClass()

    def setUp(self):
        self.f = fixture.CatalogDiscoveryTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.authorize()
        self.command = self.review()

    def review(self):
        review = self.f.authority.inspect_requirement(
            authority_requirement_id=self.f.inspection.authority_requirement_id
        )
        return dict(
            authority_requirement_id=review.authority_requirement_id,
            source_id=review.source_id,
            connection_id=review.connection_id,
            expected_selection_revision=review.selection_revision,
            expected_grant_revision=review.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def discover(self, **changes):
        return self.f.discovery.discover_command(**(self.command | changes))

    def test_result_failure_keeps_safe_diagnostics_and_known_rejection(self):
        from branespace.app.services.governance.connections.catalog import (
            context,
            runtime_observation,
        )

        with (
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
            patch.object(
                context._CatalogContext,
                "_admit_normalized",
                side_effect=RuntimeError("private catalog response canary"),
            ),
            self.assertLogs(runtime_observation.__name__, level="WARNING") as logs,
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
        self.assertEqual(len(seen), 1)
        self.assertIsNone(result.response)
        rendered = "\n".join(logs.output)
        self.assertIn("phase=catalog_result exception_families=RuntimeError", rendered)
        self.assertIn("diagnostic_code=catalog_invalid", rendered)
        self.assertNotIn("private catalog response canary", rendered)
        with self.assertLogs(runtime_observation.__name__, level="WARNING") as logs:
            runtime_observation.report_catalog_review_failure(
                ValueError("private"), phase="catalog_result", diagnostic_code="private-code"
            )
        self.assertIn("diagnostic_code=unavailable", logs.output[0])
        self.assertNotIn("private-code", logs.output[0])
        with patch.object(
            runtime_observation.logging.getLogger(runtime_observation.__name__),
            "warning",
            side_effect=RuntimeError("private logger canary"),
        ):
            for phase in ("dispatch", "credential_release", "response_admission", "catalog_result"):
                runtime_observation.report_catalog_review_failure(
                    ValueError("private"), phase=phase
                )

    def test_http_command_waits_for_busy_preparation_without_false_selection_conflict(self):
        from branespace.app.server.features.governance.connections.remote_tools import (
            AppRemoteToolEndpoint,
        )

        endpoint = object.__new__(AppRemoteToolEndpoint)
        endpoint.catalog = self.f.discovery
        command = {key: value for key, value in self.command.items() if key != "command_origin"}
        preparing, release, busy_seen = Event(), Event(), Event()
        discover = self.f.discovery.discover_command

        def credentials(*_):
            preparing.set()
            if not release.wait(5):
                raise AssertionError("Credential fixture was not released")
            return False

        def observed(**values):
            from branespace.app.services.governance.connections.catalog.discovery import (
                RemoteCatalogDiscoveryBusy,
            )

            try:
                return discover(**values)
            except RemoteCatalogDiscoveryBusy:
                busy_seen.set()
                raise

        with (
            patch(
                "branespace.app.services.governance.connections.catalog.discovery."
                "prepare_catalog_credentials",
                side_effect=credentials,
            ),
            patch.object(self.f.discovery, "discover_command", side_effect=observed),
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(endpoint.discover_catalog, **command)
            try:
                self.assertTrue(preparing.wait(5))
                second = pool.submit(
                    endpoint.discover_catalog, **(command | {"idempotency_key": str(uuid4())})
                )
                self.assertTrue(busy_seen.wait(5))
                self.assertFalse(second.done())
                release.set()
                self.assertEqual(first.result(timeout=5).status, "observed")
                self.assertEqual(second.result(timeout=5).status, "observed")
                self.assertEqual(len(seen), 2)
            finally:
                release.set()

    def test_successful_request_and_replacement_owner_retry_return_one_operation(self):
        before = last_event_sequence(self.f.home)
        with fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen:
            result = self.discover()
            self.assertEqual(result.status, "observed", result)
            self.assertFalse(result.duplicate)
            self.assertIsNotNone(result.response)
            repeated = self.discover()
            self.assertEqual(repeated.operation_id, result.operation_id)
            self.assertTrue(repeated.duplicate)
            self.assertIsNone(repeated.response)
            self.assertEqual(len(seen), 1)
        self.assertEqual(last_event_sequence(self.f.home), before + 3)
        self.f.discovery.close()
        self.f.authority.close()
        restarted = RemoteCatalogDiscovery(authority=self.f.authority)
        self.addCleanup(restarted.close)
        with patch("socket.getaddrinfo", side_effect=AssertionError("retry performed DNS")):
            durable = restarted.discover_command(**self.command)
            self.assertEqual(durable, repeated)
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                restarted.observation(operation_id=result.operation_id)
        self.assertEqual(last_event_sequence(self.f.home), before + 3)

    def test_in_progress_retry_and_conflicting_or_stale_intents_never_dispatch_again(self):
        responses = []
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("stale review did DNS")):
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                self.f.discovery.discover(
                    authority_requirement_id=self.command["authority_requirement_id"],
                    command_origin="local.http",
                )
            for changes in (
                {"expected_selection_revision": 2},
                {"expected_grant_revision": self.command["expected_grant_revision"] + 1},
                {"connection_id": "conn_" + "0" * 32},
            ):
                with self.assertRaises(RemoteCatalogDiscoveryConflict):
                    self.discover(**changes)
        self.assertEqual(last_event_sequence(self.f.home), before)

        def behavior(body, _):
            responses.append(self.discover())
            latest = self.f.discovery.inspect_latest(
                source_id=self.command["source_id"], connection_id=self.command["connection_id"]
            )
            self.assertEqual(latest.operation_id, responses[-1].operation_id)
            self.assertEqual(latest.status, "dispatch_started")
            self.assertIsNone(latest.response)
            with self.assertRaises(RemoteCatalogDiscoveryConflict):
                self.discover(source_id="fixture.other-source")
            return reply(body, {"tools": [tool()]})

        with fault_server(self.f.http, behavior) as seen:
            result = self.discover()
        self.assertEqual(result.status, "observed", result)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(responses), 1)
        self.assertTrue(responses[0].duplicate)
        self.assertEqual(responses[0].status, "dispatch_started")
        self.assertIsNone(responses[0].response)

    def test_failed_reservation_rolls_back_command_and_operation_before_explicit_retry(self):
        append = SQLiteEventStore.append

        def failed(store, **values):
            result = append(store, **values)
            if values["event_type"] == CATALOG_EVENTS[0]:
                raise RuntimeError("fixture_private_reservation_failure")
            return result

        before = last_event_sequence(self.f.home)
        with (
            patch.object(SQLiteEventStore, "append", failed),
            patch("socket.getaddrinfo", side_effect=AssertionError("failed reserve did DNS")),
        ):
            refused = self.discover()
        self.assertEqual(refused.status, "unavailable")
        self.assertEqual(refused.dispatch_status, "not_started")
        self.assertEqual(last_event_sequence(self.f.home), before)
        with fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen:
            result = self.discover()
        self.assertEqual(result.status, "observed", result)
        self.assertFalse(result.duplicate)
        self.assertEqual(len(seen), 1)
        self.assertEqual(last_event_sequence(self.f.home), before + 3)

    def test_terminal_writer_rolls_back_both_halves_after_dispatch_without_replay(self):
        complete = SQLiteCommandIdempotencyRegistry.complete
        called = []

        def refuse_after_write(store, **options):
            complete(store, **options)
            called.append(True)
            raise RuntimeError("terminal completion interrupted")

        before = last_event_sequence(self.f.home)
        with (
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})) as sent,
            patch.object(SQLiteCommandIdempotencyRegistry, "complete", refuse_after_write),
            self.assertRaises(RemoteCatalogDiscoveryOutcomeUnknown),
        ):
            self.discover()
        self.assertTrue(called)
        self.assertEqual(len(sent), 1)
        self.assertEqual(last_event_sequence(self.f.home), before + 2)
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("replayed unresolved dispatch")
        ):
            retry = self.discover()
        self.assertTrue(retry.duplicate)
        self.assertIsNone(retry.response)

    def test_lost_completion_acknowledgement_withholds_contents_and_retry_is_metadata_only(self):
        get = SQLiteCommandIdempotencyRegistry.get

        def lost(store, **values):
            result = get(store, **values)
            if (
                result is not None
                and result.scope.command_name == "kernel.agent_tools.catalog.discover"
                and result.state is CommandIdempotencyRecordState.COMPLETED
            ):
                raise RuntimeError("fixture_private_completion_acknowledgement")
            return result

        with (
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
            patch.object(SQLiteCommandIdempotencyRegistry, "get", lost),
            self.assertRaises(RemoteCatalogDiscoveryOutcomeUnknown),
        ):
            self.discover()
        self.assertEqual(len(seen), 1)
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("retry performed DNS")):
            result = self.discover()
        self.assertEqual(result.status, "observed")
        self.assertTrue(result.duplicate)
        self.assertIsNone(result.response)
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.f.discovery.observation(operation_id=result.operation_id)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_reservation_race_after_a_missing_preflight_still_reuses_the_original_operation(self):
        with fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})):
            first = self.discover()
        self.assertEqual(first.status, "observed")
        read = self.f.discovery._duplicate
        calls = []

        def missing(command):
            calls.append(command)
            return None if len(calls) == 1 else read(command)

        before = last_event_sequence(self.f.home)
        with (
            patch.object(self.f.discovery, "_duplicate", missing),
            patch("socket.getaddrinfo", side_effect=AssertionError("losing reservation did DNS")),
        ):
            repeated = self.discover()
        self.assertEqual(len(calls), 2)
        self.assertTrue(repeated.duplicate)
        self.assertEqual(repeated.operation_id, first.operation_id)
        self.assertIsNone(repeated.response)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_oauth_preparation_failure_never_hides_a_racing_exact_catalog_receipt(self):
        with fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})):
            first = self.discover()
        read = self.f.discovery._duplicate
        before = last_event_sequence(self.f.home)
        for missing_reads in (0, 1):
            with self.subTest(missing_reads=missing_reads):
                calls = []

                def missing(command, calls=calls, missing_reads=missing_reads):
                    calls.append(command)
                    return None if len(calls) <= missing_reads else read(command)

                with (
                    patch.object(self.f.discovery, "_duplicate", missing),
                    patch(
                        "branespace.app.services.governance.connections.catalog.discovery.prepare_catalog_credentials",
                        side_effect=RemoteCatalogOAuthRecoveryRequired,
                    ) as prepare,
                    patch("socket.getaddrinfo", side_effect=AssertionError("retry performed DNS")),
                ):
                    repeated = self.discover()
                self.assertEqual(prepare.call_count, missing_reads)
                self.assertTrue(repeated.duplicate)
                self.assertEqual(repeated.operation_id, first.operation_id)
                self.assertIsNone(repeated.response)
                self.assertEqual(last_event_sequence(self.f.home), before)
